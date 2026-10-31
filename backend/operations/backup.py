"""Append-only content-addressed backups and bounded, verified isolated restores."""
import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def reject_link(path):
    path=Path(path).absolute()
    for p in (path,*path.parents):
        if p.exists() and (p.is_symlink() or getattr(p,'is_junction',lambda:False)()):
            raise ValueError('linked_backup_path')
    return path


def safe_relative(value):
    value=str(value)
    if not value or '\\' in value or ':' in value or any(c in value for c in '\x00\r\n'):
        raise ValueError('unsafe_backup_relative_path')
    p=Path(value)
    if p.is_absolute() or any(x in ('..','.') for x in value.split('/')) or '' in value.split('/'):
        raise ValueError('unsafe_backup_relative_path')
    return p


def atomic_json(path,data):
    path=reject_link(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x',encoding='utf-8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
        os.replace(temp,path)
    finally:
        if temp.exists():temp.unlink()


def put_object(store,source,expected=None):
    source=reject_link(source);store=reject_link(store)
    before=source.stat();sha=expected or digest(source)
    if len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha):raise ValueError('invalid_object_sha')
    target=reject_link(store/'objects'/sha[:2]/sha);target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        if digest(target)!=sha:raise ValueError('backup_object_corrupt')
        if digest(source)!=sha:raise ValueError('source_changed')
    else:
        temp=target.with_name(sha+'.'+uuid.uuid4().hex+'.tmp')
        try:
            h=hashlib.sha256()
            with source.open('rb') as src,temp.open('xb') as dest:
                for block in iter(lambda:src.read(1024*1024),b''):
                    dest.write(block);h.update(block)
                dest.flush();os.fsync(dest.fileno())
            if h.hexdigest()!=sha:raise ValueError('source_sha_changed')
            os.replace(temp,target)
        finally:
            if temp.exists():temp.unlink()
    after=source.stat()
    if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('source_changed_during_backup')
    return {'sha256':sha,'bytes':after.st_size}


def check_database(path):
    c=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
    try:
        if c.execute('pragma integrity_check').fetchone()[0]!='ok':raise ValueError('database_integrity_failed')
        if c.execute('pragma foreign_key_check').fetchone() is not None:raise ValueError('database_foreign_keys_failed')
    finally:c.close()


def create_backup(database,store,entries,*,roots,progress=lambda n:None):
    """entries: root-name, relative path, source path, optional frozen SHA."""
    database=reject_link(database);store=reject_link(store)
    for root in roots.values():
        root=reject_link(root)
        if store.resolve().is_relative_to(root.resolve()) or root.resolve().is_relative_to(store.resolve()):
            raise ValueError('backup_store_overlaps_source')
    store.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(store).free<max(database.stat().st_size*3,512*1024*1024):raise ValueError('backup_disk_space_low')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid.uuid4().hex[:8]
    snapshot=store/'snapshots'/stamp;snapshot.mkdir(parents=True,exist_ok=False)
    dbcopy=snapshot/'registry.sqlite3'
    src=sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True);dest=sqlite3.connect(dbcopy)
    try:src.backup(dest,pages=2048,sleep=.05)
    finally:src.close();dest.close()
    check_database(dbcopy);files=[];seen=set()
    for index,entry in enumerate(entries,1):
        name=entry['root'];rel=safe_relative(entry['relative_path']);source=reject_link(entry['source'])
        if name not in roots or source.resolve()!= (Path(roots[name])/rel).resolve():raise ValueError('source_root_mismatch')
        identity=(name,rel.as_posix())
        if identity in seen:raise ValueError('duplicate_manifest_path')
        seen.add(identity)
        saved=put_object(store,source,entry.get('sha256'))
        files.append({'root':name,'relative_path':rel.as_posix(),**saved})
        if index%100==0:progress(index)
    # A changing source cannot be represented by a completed snapshot.
    for entry,saved in zip(entries,files):
        if Path(entry['source']).stat().st_size!=saved['bytes']:raise ValueError('source_changed_after_copy')
    manifest={'schema':'RONGKE-OPERATIONS-BACKUP-v1','created_at':datetime.now(timezone.utc).isoformat(),
        'database':{'sha256':digest(dbcopy),'bytes':dbcopy.stat().st_size},'files':files,
        'files_count':len(files),'business_approval':False,'complete':True}
    atomic_json(snapshot/'manifest.json',manifest)
    # Root pointer is updated only after all objects and the DB are verified.
    atomic_json(store/'latest.json',{'snapshot':stamp,'manifest_sha256':digest(snapshot/'manifest.json')})
    return snapshot,manifest


def restore(snapshot,destination,*,verify_only=False):
    snapshot=reject_link(snapshot);destination=reject_link(destination)
    manifest=json.loads((snapshot/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('schema')!='RONGKE-OPERATIONS-BACKUP-v1' or manifest.get('complete') is not True:raise ValueError('incomplete_snapshot')
    if digest(snapshot/'registry.sqlite3')!=manifest['database']['sha256']:raise ValueError('database_hash_mismatch')
    store=snapshot.parent.parent
    checked=set();targets=set()
    for e in manifest['files']:
        rel=safe_relative(e['relative_path']);root=safe_relative(e['root'])
        if len(root.parts)!=1:raise ValueError('invalid_restore_root')
        key=(root.as_posix(),rel.as_posix())
        if key in targets:raise ValueError('duplicate_restore_path')
        targets.add(key)
        sha=e['sha256']
        if len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha):raise ValueError('invalid_object_sha')
        obj=reject_link(store/'objects'/sha[:2]/sha)
        if sha not in checked:
            if obj.stat().st_size!=e['bytes'] or digest(obj)!=sha:raise ValueError('restore_object_hash_mismatch')
            checked.add(sha)
    check_database(snapshot/'registry.sqlite3')
    if verify_only:return {'verified_files':len(targets),'verified_objects':len(checked),'database_integrity':'ok'}
    if destination.exists():raise ValueError('restore_destination_must_not_exist')
    destination.mkdir(parents=True,exist_ok=False)
    shutil.copyfile(snapshot/'registry.sqlite3',destination/'registry.sqlite3')
    for e in manifest['files']:
        dest=destination/safe_relative(e['root'])/safe_relative(e['relative_path']);dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(store/'objects'/e['sha256'][:2]/e['sha256'],dest)
        if digest(dest)!=e['sha256']:raise ValueError('restored_file_hash_mismatch')
    return {'restored_files':len(targets),'verified_objects':len(checked),'database_integrity':'ok'}

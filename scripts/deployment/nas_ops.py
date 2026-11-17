"""Host operations. Restore always targets a new directory, never the live registry."""
import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/volume1/docker/rongke-workbench')
COMPOSE = ['docker','compose','-f',str(ROOT/'compose.nas-business.yml')]
if (ROOT/'config/cloudflare-origin-installed').is_file():
    COMPOSE += ['-f',str(ROOT/'compose.nas-cloudflare.yml')]
if (ROOT/'config/office-preview-installed').is_file():
    COMPOSE += ['-f',str(ROOT/'compose.nas-office.yml')]

def run(*args):
    subprocess.run(list(args),cwd=ROOT,check=True)

def backup():
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    directory = ROOT/'backups'/stamp
    directory.mkdir(mode=0o700)
    run(*COMPOSE,'stop','web')
    try:
        db = ROOT/'data/database/registry.sqlite3'
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(directory/'registry.sqlite3') as dst:
            src.backup(dst)
            assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            assert not dst.execute('PRAGMA foreign_key_check').fetchall()
        with tarfile.open(directory/'state.tar','w') as tar:
            for name in ['config','data/runtime','proxy-data','proxy-config']:
                tar.add(ROOT/name,arcname=name)
            tar.add(ROOT/'compose.nas-business.yml',arcname='compose.nas-business.yml')
        manifest = {}
        for p in directory.iterdir():
            with p.open('rb') as f:
                manifest[p.name] = hashlib.file_digest(f, 'sha256').hexdigest()
            p.chmod(0o600)
        (directory/'SHA256.json').write_text(json.dumps(manifest,indent=2))
    finally:
        run(*COMPOSE,'start','web')
    print(directory)
    return directory

def restore(directory, target):
    directory,target = Path(directory).resolve(),Path(target).resolve()
    if target.exists() or not target.is_relative_to(ROOT/'restore-drills'):
        raise SystemExit('Restore requires a NEW target under restore-drills; live overwrite is forbidden')
    for name,expected in json.loads((directory/'SHA256.json').read_text()).items():
        with (directory/name).open('rb') as f:
            actual=hashlib.file_digest(f, 'sha256').hexdigest()
        assert actual==expected,name
    target.mkdir(parents=True,mode=0o700)
    with tarfile.open(directory/'state.tar') as tar:
        # NAS ships Python 3.11.2, before tarfile's extraction filters.
        # Never materialize archive links/devices or trust archive ownership.
        for member in tar:
            destination=(target/member.name).resolve()
            if not destination.is_relative_to(target) or member.issym():
                raise ValueError('Unsafe archive path or symbolic link')
            if member.isdir():
                destination.mkdir(parents=True,exist_ok=True,mode=0o700)
            elif member.isfile() or member.islnk():
                destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                with tar.extractfile(member) as src,destination.open('xb') as dst:
                    shutil.copyfileobj(src,dst)
                destination.chmod(0o600)
            else:
                raise ValueError('Unsupported archive entry')
    (target/'data/database').mkdir(parents=True)
    with sqlite3.connect((directory/'registry.sqlite3').as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(target/'data/database/registry.sqlite3') as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        assert not dst.execute('PRAGMA foreign_key_check').fetchall()
    (target/'data/NAS_BUSINESS_COPY').write_text('Disposable restore drill\n')
    print('Verified restore:',target)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['start','stop','status','update','backup','restore'])
    parser.add_argument('--backup')
    parser.add_argument('--target')
    args=parser.parse_args()
    if args.action=='backup':backup()
    elif args.action=='restore':restore(args.backup,args.target)
    elif args.action=='start':run(*COMPOSE,'up','-d','--no-build')
    elif args.action=='stop':run(*COMPOSE,'stop')
    elif args.action=='status':run(*COMPOSE,'ps')
    elif args.action=='update':
        backup()
        run(*COMPOSE,'build','web')
        run(*COMPOSE,'run','--rm','--no-deps','web','python','manage.py','migrate','--check')
        run(*COMPOSE,'up','-d','--no-build')

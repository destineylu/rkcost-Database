"""Backup preview only, hash originals/runtime, resolve identities; never open formal DB.

Run with the original Windows venv, from this isolated worktree.
Generated archives contain private business data and are never Git artifacts.
"""
import argparse
import hashlib
import json
import ntpath
import sqlite3
import tarfile
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--source', required=True)
    ap.add_argument('--output', required=True)
    args = ap.parse_args()
    root = Path(args.source).resolve()
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=False)
    db = root / 'tmp/uiux/registry-preview.sqlite3'
    snapshot = out / 'registry.sqlite3'
    with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True) as src, sqlite3.connect(snapshot) as dst:
        src.backup(dst)
    c = sqlite3.connect(snapshot)
    integrity = c.execute('PRAGMA integrity_check').fetchall()
    foreign = c.execute('PRAGMA foreign_key_check').fetchall()
    tables = [t for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    counts = {t: c.execute('SELECT count(*) FROM "'+t+'"').fetchone()[0] for t in tables}
    assert integrity == [('ok',)] and not foreign, (integrity, foreign[:10])
    print('Consistent snapshot complete', flush=True)
    files = []
    hashes = {}
    by_hash = {}
    def register(p, target):
        value = digest(p)
        item = {'path': target, 'size': p.stat().st_size, 'sha256': value}
        files.append(item)
        hashes[str(p.resolve()).casefold()] = item
        by_hash.setdefault(value, item)
        return item
    original_root = root / '融科'
    for i,p in enumerate(sorted(original_root.rglob('*'))):
        if p.is_file():
            if p.is_symlink():
                raise RuntimeError('Source symlink: '+str(p))
            register(p, 'originals/' + p.relative_to(original_root).as_posix())
        if i % 500 == 0:
            print('Hashing originals', i, flush=True)
    runtime = root / 'tmp/uiux/runtime'
    excluded = {'model-provider','desktop-opener','backups','operations'}
    runtime_files = []
    for directory in sorted(runtime.iterdir()):
        if not directory.is_dir() or directory.name in excluded:
            continue
        for p in sorted(directory.rglob('*')):
            if not p.is_file() or p.suffix in {'.key','.pem'} or p.name.endswith(('-wal','-shm')):
                continue
            relative = p.relative_to(runtime)
            target = 'data/runtime/' + relative.as_posix()
            copy_source = p
            # Copy every SQLite index consistently as well.
            if p.suffix in {'.sqlite3', '.db'}:
                copy_source = out / 'indexes' / relative
                copy_source.parent.mkdir(parents=True,exist_ok=True)
                with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(copy_source) as dst:
                    src.backup(dst)
            item = register(copy_source,target)
            hashes[str(p.resolve()).casefold()] = item
            runtime_files.append((copy_source,target))
    consolidation = json.loads((runtime/'source-consolidation/path_map.json').read_text(encoding='utf-8'))
    entries = {k.replace('\\','/').casefold():v['new'] for k,v in consolidation['entries'].items()}
    refs = list(c.execute('SELECT o.original_path,a.sha256 FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id'))
    refs += [(str(PureWindowsPath(a)/b),s) for a,b,s in c.execute('SELECT original_root,relative_path,source_sha256 FROM core_nativeexcelsource')]
    mapping, issues, resolved = {}, [], []
    for text,sha in refs:
        canonical = ntpath.normpath(text).casefold()
        parts = PureWindowsPath(text).parts
        candidate = None
        for legacy in [str(original_root),r'D:\程序\database\融科']:
            prefix = ntpath.normpath(legacy).casefold()+'\\'
            if canonical.startswith(prefix):
                candidate = original_root.joinpath(*PureWindowsPath(canonical[len(prefix):]).parts)
                break
        if candidate is None and parts and parts[0]=='融科':
            candidate = original_root.joinpath(*parts[1:])
        if candidate is None:
            normalized = text.replace('\\','/')
            for segment in ['/tmp/uiux/runtime/','/runtime/registry/']:
                if segment in normalized:
                    candidate = runtime / normalized.split(segment,1)[1]
                    break
        item = hashes.get(str(candidate.resolve()).casefold()) if candidate else None
        if item is None and candidate and candidate.is_relative_to(original_root):
            rel = candidate.relative_to(original_root).parts
            if rel and rel[0]=='融科':
                new = entries.get('/'.join(rel[1:]).casefold())
                if new:
                    item = hashes.get(str((original_root/'融科2025-2026合同成本'/new).resolve()).casefold())
        # Content identity is authoritative; same-hash relocation does not alter stored occurrence identity.
        if item is None or item['sha256'] != sha:
            item = by_hash.get(sha)
        if item and item['sha256']==sha:
            mapping[canonical] = '/' + item['path'].replace('data/runtime/','data/runtime/',1)
            resolved.append({'identity':text,'sha256':sha,'target':mapping[canonical]})
        else:
            issues.append({'identity':text,'expected_sha256':sha,'reason':'no matching copied content'})
    report = {'created_at':datetime.now(timezone.utc).isoformat(), 'source_db':'tmp/uiux/registry-preview.sqlite3',
              'snapshot_sha256':digest(snapshot), 'integrity':integrity,'foreign_key_errors':foreign,
              'table_counts':counts,'files':files,'resolved_references':len(resolved),'missing_references':issues,
              'original_count':sum(f['path'].startswith('originals/') for f in files),
              'original_bytes':sum(f['size'] for f in files if f['path'].startswith('originals/')),
              'excluded_runtime_directories':sorted(excluded)}
    (out/'migration-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (out/'source-path-map.json').write_text(json.dumps(mapping,ensure_ascii=False),encoding='utf-8')
    (out/'resolved-references.json').write_text(json.dumps(resolved,ensure_ascii=False),encoding='utf-8')
    print('References resolved',len(resolved),'missing',len(issues),flush=True)
    with tarfile.open(out/'business-copy.tar','w') as tar:
        tar.add(snapshot,arcname='data/database/registry.sqlite3')
        for p in original_root.rglob('*'):
            if p.is_file():tar.add(p,arcname='originals/'+p.relative_to(original_root).as_posix(),recursive=False)
        for p,target in runtime_files:tar.add(p,arcname=target,recursive=False)
        for name in ['migration-report.json','resolved-references.json','source-path-map.json']:
            tar.add(out/name,arcname='config/'+name)
    print(json.dumps({k:report[k] for k in ['original_count','original_bytes','resolved_references']}) ,flush=True)

if __name__ == '__main__':
    main()

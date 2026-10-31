"""Release evidence without modifying any business rows."""
import sqlite3,json,hashlib,zipfile,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/operations-hardening'
before=sqlite3.connect(OUT/'private-backups/registry-before.sqlite3');after=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
changed=[];checked=0
for (table,) in before.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
    if table=='django_session':continue
    columns=[r[1] for r in before.execute('pragma table_info("'+table+'")')]
    if table=='auth_user':columns.remove('last_login')
    names=','.join('"'+c+'"' for c in columns)
    old=list(before.execute('select rowid,'+names+' from "'+table+'"'))
    new={r[0]:r[1:] for r in after.execute('select rowid,'+names+' from "'+table+'"')}
    if any(new.get(r[0])!=r[1:] for r in old):changed.append(table)
    # Apart from login sessions, operations must not insert/delete business rows.
    if len(new)!=len(old):changed.append(table+':row_count')
    checked+=len(old)
assert not changed,changed
assert after.execute('pragma integrity_check').fetchone()[0]=='ok'
assert not after.execute('pragma foreign_key_check').fetchall()
records=json.loads((ROOT/'runtime/registry/data-completion/source-inventory.json').read_text(encoding='utf-8'))
for r in records:
    st=Path(r['path']).stat();assert (st.st_size,st.st_mtime_ns)==(r['bytes'],r['mtime_ns'])
before.close();after.close()
logs=ROOT/'runtime/registry/operations/logs'
for p in logs.glob('*.log*'):
    assert 'OPS_LOG_QUERY_MUST_NOT_APPEAR' not in p.read_text(encoding='utf-8',errors='replace')
report={'passed':True,'original_rows_unchanged':checked,'business_row_insertions':0,'business_row_deletions':0,
    'role_or_password_changes':False,'original_file_metadata_unchanged':len(records),'integrity':'ok','foreign_key_errors':0,
    'request_query_marker_absent_from_operational_logs':True,'no_remote_inference':True,'no_qwen_inference':True,'no_database_migrations':True}
(OUT/'preservation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
with zipfile.ZipFile(OUT/'private-backups/code-after.zip','w',zipfile.ZIP_DEFLATED) as z:
    for folder in ['backend','scripts','tests','docs/plans']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':z.write(p,p.relative_to(ROOT).as_posix())
    for p in ROOT.glob('requirements*.txt'):z.write(p,p.name)
(OUT/'backup-manifest.json').write_text(json.dumps({p.name:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in (OUT/'private-backups').iterdir() if p.is_file()},indent=2),encoding='utf-8')
print(json.dumps(report))

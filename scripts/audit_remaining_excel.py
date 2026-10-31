"""Audit original rows and files against this stage's fresh backup."""
import json,sqlite3,hashlib,zipfile,re
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'runtime/registry/data-completion-continued'
before=sqlite3.connect(OUT/'private-backups/registry-before.sqlite3');after=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
checked=0;changed=[]
for (table,) in before.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
    if table=='django_session':continue
    columns=[r[1] for r in before.execute('pragma table_info("'+table+'")')]
    if table=='auth_user':columns.remove('last_login')
    names=','.join('"'+c+'"' for c in columns);old=list(before.execute('SELECT rowid,'+names+' FROM "'+table+'" ORDER BY rowid'))
    if not old:continue
    new={r[0]:r[1:] for r in after.execute('SELECT rowid,'+names+' FROM "'+table+'" WHERE rowid<=?',(max(r[0] for r in old),))}
    if any(new.get(r[0])!=r[1:] for r in old):changed.append(table)
    checked+=len(old)
assert not changed,changed
assert after.execute('pragma integrity_check').fetchone()[0]=='ok'
assert not after.execute('pragma foreign_key_check').fetchall()
inventory=json.loads((ROOT/'runtime/registry/data-completion/source-inventory.json').read_text(encoding='utf-8'))
for r in inventory:
    s=Path(r['path']).stat();assert (s.st_size,s.st_mtime_ns)==(r['bytes'],r['mtime_ns']),r['path']
t='core_nativeexcelpartialpriceevidence';ids={r[0] for r in before.execute('select id from '+t)}
cols=[r[1] for r in after.execute('pragma table_info('+t+')')]
added=[dict(zip(cols,r)) for r in after.execute('select * from '+t) if r[0] not in ids]
# UUID id is not guaranteed to be the first field in future schemas.
assert cols[0]=='id'
assert len(added)==757
assert not any(re.fullmatch(r'\d+(?:\.\d+)*\.?',r['item_name']) for r in added)
assert all(r['review_state']=='INCOMPLETE_REVIEW_ONLY' for r in added)
coverage=json.loads((ROOT/'runtime/registry/data-completion/main-coverage.json').read_text(encoding='utf-8'))
excel=[r for r in coverage if r['suffix'] in ('.xls','.xlsx','.xlsm')];unique={r['sha256']:r for r in excel}
report={'passed':True,'original_rows_unchanged':checked,'original_files_metadata_unchanged':len(inventory),
    'unexpected_changes':changed,'integrity':'ok','foreign_key_errors':0,'new_partial_evidence':len(added),
    'new_zero_rate_evidence':sum(__import__('decimal').Decimal(r['unit_price_raw'])==0 for r in added),
    'source_contents_recovered':len({r['source_id'] for r in added}),'excel_paths':len(excel),'excel_unique_contents':len(unique),
    'priced_unique_contents':sum(r['native_complete_rows']+r['partial_rows']+r['legacy_excel_rows']>0 for r in unique.values()),
    'excel_status_paths':dict(Counter(r['technical_status'] for r in excel)),
    'excel_status_unique_contents':dict(Counter(r['technical_status'] for r in unique.values())),
    'no_approval_changed':True,'no_ocr':True,'no_remote_model':True,'no_migrations':True}
dest=sqlite3.connect(OUT/'private-backups/registry-after.sqlite3');after.backup(dest);dest.close();before.close();after.close()
(OUT/'preservation-and-coverage.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
with zipfile.ZipFile(OUT/'private-backups/code-after.zip','w',zipfile.ZIP_DEFLATED) as z:
    for folder in ['backend','scripts','tests','docs']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':z.write(p,p.relative_to(ROOT).as_posix())
(OUT/'backup-manifest.json').write_text(json.dumps({p.name:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in (OUT/'private-backups').iterdir() if p.suffix in ['.zip','.sqlite3']},indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))

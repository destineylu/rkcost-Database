"""Verify append-only ingest against the exact original DB and snapshot originals."""
import json,sqlite3,hashlib,zipfile
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'runtime/registry/data-completion';before=sqlite3.connect(OUT/'private-backups/registry-before.sqlite3');after=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
changed=[];checked=0
for (table,) in before.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
    if table=='django_session':continue
    columns=[x[1] for x in before.execute('pragma table_info("'+table+'")')]
    if table=='auth_user':columns.remove('last_login')
    names=','.join('"'+c+'"' for c in columns)
    old=list(before.execute('SELECT rowid,'+names+' FROM "'+table+'" ORDER BY rowid'))
    if not old:continue
    new=dict((r[0],r[1:]) for r in after.execute('SELECT rowid,'+names+' FROM "'+table+'" WHERE rowid<=? ORDER BY rowid',(max(r[0] for r in old),)))
    if any(new.get(r[0])!=r[1:] for r in old):changed.append(table)
    checked+=len(old)
assert not changed,changed
assert after.execute('pragma integrity_check').fetchone()[0]=='ok';assert not after.execute('pragma foreign_key_check').fetchall()
records=json.loads((OUT/'source-inventory.json').read_text(encoding='utf-8'));source_changes=[]
for record in records:
    st=Path(record['path']).stat()
    if st.st_size!=record['bytes'] or st.st_mtime_ns!=record['mtime_ns']:source_changes.append(record['path'])
assert not source_changes
rows=json.loads((OUT/'main-coverage.json').read_text(encoding='utf-8'));excel=[r for r in rows if r['suffix'] in ['.xlsx','.xls','.xlsm']]
unique={r['sha256']:r for r in excel}
no_price=[r for r in unique.values() if r['technical_status']=='REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW']
(OUT/'仍无可靠价格明细的Excel.json').write_text(json.dumps(no_price,ensure_ascii=False,indent=2),encoding='utf-8')
db=sqlite3.connect(OUT/'private-backups/registry-after.sqlite3');after.backup(db);db.close()
report={'passed':True,'original_database_rows_unchanged':checked,'unexpected_changed_tables':changed,'original_files_unchanged':len(records),
    'integrity':'ok','foreign_key_errors':0,'all_paths':len(rows),'excel_paths':len(excel),'excel_unique_contents':len(unique),
    'excel_price_evidence_contents':sum(r['native_complete_rows']+r['partial_rows']+r['legacy_excel_rows']>0 for r in unique.values()),
    'excel_status_paths':dict(Counter(r['technical_status'] for r in excel)),'excel_status_unique_contents':dict(Counter(r['technical_status'] for r in unique.values())),
    'all_format_status_paths':dict(Counter(r['technical_status'] for r in rows)),
    'business_approval_changed':False,'raw_files_copied_or_modified':False,'ocr_executed':False}
(OUT/'preservation-and-coverage.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
with zipfile.ZipFile(OUT/'private-backups/code-after.zip','w',zipfile.ZIP_DEFLATED) as z:
    for folder in ['backend','scripts','tests','docs']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc':z.write(p,p.relative_to(ROOT).as_posix())
(OUT/'backup-manifest.json').write_text(json.dumps({p.name:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in (OUT/'private-backups').iterdir() if p.suffix in ['.zip','.sqlite3']},indent=2),encoding='utf-8')
before.close();after.close();print(json.dumps(report,ensure_ascii=False))

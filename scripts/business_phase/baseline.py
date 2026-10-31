"""Online consistent backup, code snapshot and original-column manifest."""
import sqlite3,json,hashlib,zipfile,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/business-phase';OUT.mkdir(parents=True,exist_ok=True)
target=OUT/'registry-before-business-phase.sqlite3'
if target.exists():raise SystemExit('Baseline already exists; refusing overwrite')
source=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3');dest=sqlite3.connect(target);source.backup(dest);source.close()
manifest={}
for (table,) in dest.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
    cols=[x[1] for x in dest.execute('pragma table_info("'+table+'")')]
    manifest[table]={'columns':cols,'count':dest.execute('select count(*) from "'+table+'"').fetchone()[0]}
with tempfile.TemporaryDirectory() as temporary:
    check=sqlite3.connect(Path(temporary)/'restored.sqlite3');dest.backup(check);assert check.execute('pragma integrity_check').fetchone()[0]=='ok';check.close()
dest.close();(OUT/'baseline-tables.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
with zipfile.ZipFile(OUT/'code-before-business-phase.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for folder in ['backend','scripts','tests']:
        for path in (ROOT/folder).rglob('*'):
            if path.is_file() and path.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in path.parts:archive.write(path,path.relative_to(ROOT).as_posix())
print(json.dumps({'backup_restored_integrity':'ok','tables':len(manifest),'original_quotes':manifest['quotation_quotedraft']['count'],'original_quote_lines':manifest['quotation_quoteline']['count']}))

"""Read-only baseline and a private copy of the existing 8899 preview. No user changes."""
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
SOURCE=Path(r'D:\程序\cost-database')
TARGET=ROOT/'tmp'/'permissions-preview'
def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()
def account(path):
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        row=db.execute("SELECT id,username,is_active,is_staff,is_superuser FROM auth_user WHERE lower(username)='rk'").fetchone()
        return {'account':row,'groups':db.execute('SELECT group_id FROM auth_user_groups WHERE user_id=? ORDER BY group_id',(row[0],)).fetchall() if row else [],
            'permissions':db.execute('SELECT permission_id FROM auth_user_user_permissions WHERE user_id=? ORDER BY permission_id',(row[0],)).fetchall() if row else []}
    finally: db.close()
TARGET.mkdir(parents=True,exist_ok=True)
baseline={}
for path in (SOURCE/'runtime'/'registry'/'registry.sqlite3',SOURCE/'tmp'/'uiux'/'registry-preview.sqlite3'):
    if path.exists():
        baseline[str(path)]={'sha256':sha(path),'size':path.stat().st_size,'rk':account(path)}
baseline_path=TARGET/'protected-baseline.json'
if not baseline_path.exists():
    baseline_path.write_text(json.dumps(baseline,ensure_ascii=False,indent=2),encoding='utf-8')
destination=TARGET/'preview.sqlite3'
if destination.exists():
    raise SystemExit('Private preview already exists; refusing to replace it')
original=SOURCE/'tmp'/'uiux'/'registry-preview.sqlite3'
db=sqlite3.connect(original.as_uri()+'?mode=ro',uri=True)
try:
    copy=sqlite3.connect(destination)
    try: db.backup(copy)
    finally: copy.close()
finally: db.close()
runtime=TARGET/'runtime'
runtime.mkdir(exist_ok=True)
for folder in ('source-consolidation','native-uploads','formal-work-uploads','supplier-files','price-candidates','price-review-batch',
    'machine-price-catalog','data-completion','data-completion-continued','v9-human-review','model-provider'):
    src=SOURCE/'tmp'/'uiux'/'runtime'/folder
    if src.is_dir():
        shutil.copytree(src,runtime/folder,dirs_exist_ok=True)
fixture_root=ROOT/'data'/'gold'/'framework-086'
fixture_root.mkdir(parents=True,exist_ok=True)
for name in ('development-hypothesis-v1.json','development-work-order-hypothesis-v1.json','price-facts.json'):
    src=SOURCE/'data'/'gold'/'framework-086'/name
    if src.is_file() and not (fixture_root/name).exists():
        shutil.copy2(src,fixture_root/name)
print(json.dumps({'private_database':str(destination),'size':destination.stat().st_size,'protected_files':len(baseline)},ensure_ascii=False))

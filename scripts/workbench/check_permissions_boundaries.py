"""Verify that protected original DBs and RK grants still match the initial baseline."""
import hashlib
import json
import sqlite3
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'tmp'/'permissions-preview'
baseline=json.loads((OUT/'protected-baseline.json').read_text(encoding='utf-8'))
def account(path):
    db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        row=db.execute("SELECT id,username,is_active,is_staff,is_superuser FROM auth_user WHERE lower(username)='rk'").fetchone()
        result={'account':row,'groups':db.execute('SELECT group_id FROM auth_user_groups WHERE user_id=? ORDER BY group_id',(row[0],)).fetchall() if row else [],
            'permissions':db.execute('SELECT permission_id FROM auth_user_user_permissions WHERE user_id=? ORDER BY permission_id',(row[0],)).fetchall() if row else []}
        return json.loads(json.dumps(result))
    finally:
        db.close()
checks=[]
for filename,expected in baseline.items():
    path=Path(filename)
    with path.open('rb') as stream:
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    checks.append({'path':filename,'database_bytes_unchanged':digest==expected['sha256'],
        'rk_account_and_grants_unchanged':account(path)==expected['rk'],'sha256':digest})
preview_rk=next(value['rk'] for key,value in baseline.items() if key.endswith('registry-preview.sqlite3'))
checks.append({'path':str(OUT/'preview.sqlite3'),'rk_account_and_grants_unchanged':account(OUT/'preview.sqlite3')==preview_rk})
result={'checks':checks,'passed':all(all(value for key,value in check.items() if key.endswith('_unchanged')) for check in checks)}
(OUT/'protected-final-check.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False,indent=2))
if not result['passed']:
    raise SystemExit(1)

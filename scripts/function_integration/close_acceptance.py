"""Disable only disposable-copy accounts and remove transient browser credentials."""
import sqlite3,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/function-integration'
db=sqlite3.connect(ROOT/'tmp/function-integration-acceptance/registry-test.sqlite3')
names=['function-integration-fixture','e2e-vendor-a']
for name in names:db.execute('update auth_user set is_active=0 where username=?',(name,))
db.execute('delete from django_session');db.commit();db.close()
credential=OUT/'.browser-credentials.json'
if credential.exists():credential.unlink()
(OUT/'acceptance-cleanup.json').write_text(json.dumps({'isolated_accounts_disabled':names,'isolated_sessions_removed':True,'transient_credentials_removed':True,'formal_accounts_unchanged':True},indent=2),encoding='utf8')
print('Disposable acceptance accounts disabled; transient credentials removed.')

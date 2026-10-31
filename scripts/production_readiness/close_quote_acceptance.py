"""Disable the isolated technical account and remove its temporary credential."""
import sqlite3,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/production-readiness';path=ROOT/'tmp/production-readiness/quote-acceptance.sqlite3'
assert path.resolve().parent==(ROOT/'tmp/production-readiness').resolve()
db=sqlite3.connect(path)
with db:
    count=db.execute("select count(*) from auth_user where username='readiness-fixture-quoter'").fetchone()[0]
    db.execute("update auth_user set is_active=0 where username='readiness-fixture-quoter'")
    db.execute('delete from django_session')
assert db.execute('pragma integrity_check').fetchone()[0]=='ok';db.close()
credentials=OUT/'private-backups/.quote-credentials.json';credentials.unlink(missing_ok=True)
(OUT/'isolated-cleanup.json').write_text(json.dumps({'isolated_account_disabled':count,'temporary_credentials_removed':not credentials.exists(),'isolated_sessions_deleted':True,'main_database_touched':False},ensure_ascii=False,indent=2),encoding='utf8')
print('Disabled isolated technical quoter; temporary credentials and sessions removed.')

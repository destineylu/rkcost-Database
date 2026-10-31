"""Disable only this phase's isolated fixtures; main registry is never opened."""
import sqlite3,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
test=(ROOT/'tmp/business-phase-acceptance/registry-test.sqlite3').resolve()
assert test.parent==(ROOT/'tmp/business-phase-acceptance').resolve()
db=sqlite3.connect(test)
users=db.execute("select id,username from auth_user where username like 'business-fixture-%'").fetchall()
with db:
    db.executemany('update auth_user set is_active=0 where id=?',[(u[0],) for u in users])
    # The isolated database has no ongoing business sessions.
    sessions=db.execute('select count(*) from django_session').fetchone()[0]
    db.execute('delete from django_session')
assert db.execute('pragma integrity_check').fetchone()[0]=='ok';db.close()
credential=ROOT/'runtime/registry/business-phase/.browser-credentials.json'
credential.unlink(missing_ok=True)
(ROOT/'runtime/registry/business-phase/acceptance-cleanup.json').write_text(json.dumps({'isolated_database':str(test),'disabled_fixture_accounts':len(users),'deleted_isolated_sessions':sessions,'temporary_credentials_removed':not credential.exists(),'main_database_opened':False},ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps({'disabled_test_accounts':len(users),'main_database_touched':False}))

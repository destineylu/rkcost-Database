"""Compare all original Registry columns against the before-business backup."""
import sqlite3,json,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/business-phase'
old=sqlite3.connect(OUT/'registry-before-business-phase.sqlite3');new=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
allowed={'django_migrations','django_content_type','auth_permission','django_session'};results={};failures=[]
def quote(value):return '"'+value.replace('"','""')+'"'
def fingerprint(rows):return hashlib.sha256(json.dumps(sorted(json.dumps(r,ensure_ascii=False,default=str) for r in rows),ensure_ascii=False).encode()).hexdigest()
for (table,) in old.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
    if table in allowed:continue
    columns=[r[1] for r in old.execute('pragma table_info('+quote(table)+')')]
    if table=='auth_user':columns.remove('last_login')
    query='select '+','.join(quote(c) for c in columns)+' from '+quote(table)
    before=list(old.execute(query));after=list(new.execute(query));equal=fingerprint(before)==fingerprint(after)
    results[table]={'before':len(before),'after':len(after),'original_business_authorization_columns_equal':equal,'sha256':fingerprint(after)}
    if not equal:failures.append(table)
report={'passed':not failures,'tables_checked':len(results),'failures':failures,'tables':results,'operational_exclusions':{'tables':sorted(allowed),'auth_user':['last_login']},'integrity_check':new.execute('pragma integrity_check').fetchone()[0]}
(OUT/'preservation-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({'passed':report['passed'],'tables_checked':len(results),'failures':failures,'integrity_check':report['integrity_check']}));assert not failures and report['integrity_check']=='ok';old.close();new.close()

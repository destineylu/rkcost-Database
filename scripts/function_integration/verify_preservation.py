"""Read-only original-column comparison against the pre-integration SQLite backup."""
import sqlite3,hashlib,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/function-integration'
before=sqlite3.connect(f'file:{(OUT/"registry-before-function-integration.sqlite3").as_posix()}?mode=ro',uri=True)
after=sqlite3.connect(f'file:{(ROOT/"runtime/registry/registry.sqlite3").as_posix()}?mode=ro',uri=True)
def quote(x):return '"'+x.replace('"','""')+'"'
def digest(rows):
    return hashlib.sha256(json.dumps(sorted([json.dumps(r,ensure_ascii=False,default=str) for r in rows]),ensure_ascii=False).encode()).hexdigest()
tables={};failures=[]
allowed={'django_migrations','django_content_type','auth_permission','django_session'}
for (table,) in before.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
    if table in allowed:continue
    columns=[c[1] for c in before.execute('pragma table_info('+quote(table)+')')]
    if table=='auth_user':columns.remove('last_login')
    sql='select '+','.join(quote(c) for c in columns)+' from '+quote(table)
    left=list(before.execute(sql));right=list(after.execute(sql));equal=digest(left)==digest(right)
    tables[table]={'before':len(left),'after':len(right),'original_columns_equal':equal,'sha256':digest(right)}
    if not equal:failures.append(table)
result={'passed':not failures,'failures':failures,'tables':tables,'operational_exclusions':{'auth_user':['last_login'],'tables':sorted(allowed)},'integrity_check':after.execute('pragma integrity_check').fetchone()[0]}
(OUT/'preservation-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps({'passed':result['passed'],'tables_checked':len(tables),'failures':failures,'integrity_check':result['integrity_check']}))
assert result['passed'] and result['integrity_check']=='ok'
before.close();after.close()

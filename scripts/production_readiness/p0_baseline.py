"""Fresh P0 backup, no approvals or business writes."""
import sqlite3,hashlib,json,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/framework-unit-rate-p0';OUT.mkdir(parents=True,exist_ok=True);PRIVATE=OUT/'private-backups';PRIVATE.mkdir(exist_ok=True)
def fingerprint(path):
    db=sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True);result={}
    for (table,) in db.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"):
        if table in ['django_session','django_migrations']:continue
        columns=[r[1] for r in db.execute('pragma table_info("'+table+'")') if not(table=='auth_user' and r[1]=='last_login')]
        rows=sorted(json.dumps(r,ensure_ascii=False,default=str) for r in db.execute('select '+','.join('"'+c+'"' for c in columns)+' from "'+table+'"'))
        result[table]={'rows':len(rows),'sha256':hashlib.sha256('\n'.join(rows).encode()).hexdigest()}
    db.close();return result
if __name__=='__main__':
    target=PRIVATE/'registry-before-p0.sqlite3'
    if target.exists():raise SystemExit('P0 baseline exists; refusing overwrite')
    src=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3');dst=sqlite3.connect(target);src.backup(dst);src.close();assert dst.execute('pragma integrity_check').fetchone()[0]=='ok';assert not list(dst.execute('pragma foreign_key_check'));dst.close()
    (OUT/'baseline-fingerprint.json').write_text(json.dumps(fingerprint(target),ensure_ascii=False,indent=2),encoding='utf8')
    with zipfile.ZipFile(PRIVATE/'code-before-p0.zip','w',zipfile.ZIP_DEFLATED) as z:
        for folder in ['backend','scripts','tests']:
            for p in (ROOT/folder).rglob('*'):
                if p.is_file() and p.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in p.parts:z.write(p,p.relative_to(ROOT).as_posix())
        z.write(ROOT/'requirements.txt','requirements.txt')
    print('Fresh database/code backup complete; integrity and foreign keys verified.')

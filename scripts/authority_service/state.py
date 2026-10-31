"""Private baseline fingerprints; never export credentials or business rows."""
import hashlib,json,sqlite3
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def connect(path):return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)

def capture(mode):
    path=ROOT/('runtime/registry/registry.sqlite3' if mode=='registry' else 'runtime/workbench-demo/demo.sqlite3')
    with connect(path) as db:
        tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'core_%' ORDER BY name")]
        rows={}
        for table in tables:
            quoted='"'+table.replace('"','""')+'"'
            columns=[r[1] for r in db.execute('PRAGMA table_info('+quoted+')')]
            id_index=columns.index('id')
            rows[table]={str(r[id_index]):digest(r) for r in db.execute('SELECT * FROM '+quoted)}
        profiles=db.execute('SELECT id,username,is_active,is_staff,is_superuser FROM auth_user ORDER BY id').fetchall()
        perms=db.execute('SELECT user_id,permission_id FROM auth_user_user_permissions ORDER BY user_id,permission_id').fetchall()
        groups=db.execute('SELECT user_id,group_id FROM auth_user_groups ORDER BY user_id,group_id').fetchall()
        return {'rows':rows,'profiles':[list(v) for v in profiles],
            'permissions':[list(v) for v in perms],'groups':[list(v) for v in groups]}

def legacy_unchanged(baseline,current):
    return all(current['rows'][table].get(key)==sha for table,rows in baseline['rows'].items() for key,sha in rows.items())

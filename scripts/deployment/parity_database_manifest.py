"""Read-only SQLite fingerprints; emits counts/digests, never stored row contents."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3

def manifest(path):
    db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
    db.execute('BEGIN')
    result={'quick_check':db.execute('PRAGMA quick_check').fetchone()[0],
        'foreign_key_errors':len(db.execute('PRAGMA foreign_key_check').fetchall()),'tables':{}}
    tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    for table in tables:
        if not table.startswith(('core_','quotation_','suppliers_','auth_user','auth_group')):
            continue
        quoted='"'+table.replace('"','""')+'"'
        count=db.execute('SELECT COUNT(*) FROM '+quoted).fetchone()[0]
        data={'count':count}
        if table.startswith(('core_','quotation_','suppliers_')) and table not in ('core_auditevent',):
            h=hashlib.sha256()
            columns=db.execute('PRAGMA table_info('+quoted+')').fetchall()
            order=','.join('"'+r[1]+'"' for r in columns if r[5]) or 'rowid'
            for row in db.execute('SELECT * FROM '+quoted+' ORDER BY '+order):
                h.update(json.dumps(row,ensure_ascii=False,default=str,separators=(',',':')).encode())
                h.update(b'\n')
            data['sha256']=h.hexdigest()
        result['tables'][table]=data
    db.close()
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('database');p.add_argument('output')
    a=p.parse_args();Path(a.output).write_text(json.dumps(manifest(a.database),indent=2))

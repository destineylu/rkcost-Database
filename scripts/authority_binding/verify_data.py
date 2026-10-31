"""Seal/check real and demo business fingerprints, using SQLite read-only handles."""
import argparse
import hashlib
import json
import sqlite3
import sys
import urllib.request
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2];sys.stdout.reconfigure(encoding='utf8')
args=argparse.ArgumentParser();args.add_argument('--seal-baseline',action='store_true');args=args.parse_args()
OUT=ROOT/'docs/authority-binding';OUT.mkdir(exist_ok=True)

def read(path):return json.loads((ROOT/path).read_text(encoding='utf8'))
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def connect(path):return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
def fingerprint(db):
    tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'core_%' ORDER BY name")]
    result={}
    for table in tables:
        # Names come from SQLite metadata, never from request/form input.
        quoted='"'+table.replace('"','""')+'"'
        rows=sorted(db.execute('SELECT * FROM '+quoted).fetchall(),key=lambda row:tuple(str(v) for v in row))
        result[table]={'count':len(rows),'sha256':digest(rows)}
    users=db.execute('SELECT id,username,is_active,is_staff,is_superuser FROM auth_user ORDER BY id').fetchall()
    auth={t:db.execute('SELECT * FROM "'+t+'" ORDER BY 1').fetchall() for t in ['auth_user_groups','auth_user_user_permissions','auth_group_permissions']}
    auth['profiles']=users
    result['auth_scope']={'count':len(users),'sha256':digest(auth)}
    result['migrations']={'count':db.execute('SELECT count(*) FROM django_migrations').fetchone()[0],
        'sha256':digest(db.execute('SELECT app,name FROM django_migrations ORDER BY app,name').fetchall())}
    return result

checks=[]
def check(name,passed):
    assert passed,name
    checks.append(name)

dbs={mode:connect(ROOT/path) for mode,path in [('registry','runtime/registry/registry.sqlite3'),('demo','runtime/workbench-demo/demo.sqlite3')]}
current={mode:fingerprint(db) for mode,db in dbs.items()}
baseline_path=OUT/'baseline.json'
if args.seal_baseline:
    if baseline_path.exists():check('existing baseline matches; no replacement',read('docs/authority-binding/baseline.json')==current)
    else:baseline_path.write_text(json.dumps(current,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print('Sealed read-only fingerprints; no business/database writes.')
    for db in dbs.values():db.close()
    sys.exit(0)
baseline=read('docs/authority-binding/baseline.json')
for mode,db in dbs.items():
    check(mode+' all core tables, authority, histories, grants, audits and account scope unchanged',current[mode]==baseline[mode])
    check(mode+' SQLite integrity',db.execute('PRAGMA integrity_check').fetchone()[0]=='ok')
    for table in ['core_priceline','core_pricerevision','core_reviewdecision','core_pricepublication']:
        check(mode+' no formal price '+table,db.execute('SELECT count(*) FROM '+table).fetchone()[0]==0)
real=dbs['registry'];demo=dbs['demo']
check('real authority remains zero',real.execute("SELECT count(*) FROM core_contractversion WHERE authority_state='confirmed'").fetchone()[0]==0)
check('real association confirmations remain zero',real.execute("SELECT count(*) FROM core_documentlinkrevision WHERE state='confirmed'").fetchone()[0]==0)
check('real drafts zero; five prior synthetic drafts preserved',real.execute('SELECT count(*) FROM core_pricedraftrevision').fetchone()[0]==0 and demo.execute('SELECT count(*) FROM core_pricedraftrevision').fetchone()[0]==5)
check('real 27 and demo 15 sources preserved',real.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==27 and demo.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==15)
rk=real.execute("SELECT id,is_active,is_staff,is_superuser FROM auth_user WHERE username='RK'").fetchone()
check('RK active without elevated profile',rk and rk[1:]==(1,0,0))
check('RK 27 view-only grants',real.execute('SELECT count(*) FROM core_sourcegrant WHERE user_id=? AND revoked_at IS NULL',(rk[0],)).fetchone()[0]==27 and real.execute('SELECT count(*) FROM core_sourcegrant WHERE user_id=? AND can_review=1',(rk[0],)).fetchone()[0]==0)
check('RK no group or role permission',real.execute('SELECT count(*) FROM auth_user_user_permissions WHERE user_id=?',(rk[0],)).fetchone()[0]==0 and real.execute('SELECT count(*) FROM auth_user_groups WHERE user_id=?',(rk[0],)).fetchone()[0]==0)
for record in read('data/catalog/input-manifest.json')['records']:
    path=ROOT/record['path']
    check('original '+record['id'],path.stat().st_size==record['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest()==record['sha256'])
for rid,sha,size,key in real.execute('SELECT o.registry_id,a.sha256,a.size_bytes,a.storage_key FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id'):
    path=ROOT/'runtime/registry/evidence'/key
    check('controlled copy '+rid,path.stat().st_size==size and hashlib.sha256(path.read_bytes()).hexdigest()==sha)
for path,sha in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():
    check('frozen '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
active=read('runtime/registry/price-candidates/active.json');packet=read('runtime/registry/price-candidates/'+active['sha256']+'.json')
check('real mapping hash and B1 identity preserved',hashlib.sha256((ROOT/'runtime/registry/price-candidates'/ (active['sha256']+'.json')).read_bytes()).hexdigest()==active['sha256'] and active['sha256']==read('docs/pricing/mapping-verification.json')['mapping_sha256'])
check('345 candidates, 7 unknown, 35 numeric differences preserved',len(packet['records'])==345 and sum(r['unit_price_candidate'] is None for r in packet['records'])==7 and sum(r['numeric_difference_count'] for r in packet['records'])==35)
for mode,port in [('registry',8765),('demo',8767)]:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/login/',timeout=15) as response:
        check(mode+' running with no-store',response.status==200 and 'no-store' in response.headers.get('Cache-Control',''))
for db in dbs.values():db.close()
report={'task':'T10-B3.1','checks_passed':len(checks),'checks':checks,
    'real_sources':27,'real_candidates':345,'real_drafts':0,'real_authority_confirmations':0,'real_publications':0,
    'demo_sources':15,'prior_synthetic_revisions_preserved':5,'demo_publications':0,
    'database_access':'SQLite mode=ro; no business or session writes',
    'PostgreSQL_executed':False,'business_approval':False}
(OUT/'data-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='checks'}))

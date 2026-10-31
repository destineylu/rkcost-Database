"""Read-only current checkpoint integrity; historical heads are not asserted current."""
import hashlib,json,sys,uuid
from pathlib import Path
from urllib.request import urlopen
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
from scripts.authority_service.state import capture,connect,digest,legacy_unchanged
OUT=ROOT/'docs/authority-workbench'
def read(p):return json.loads((ROOT/p).read_text(encoding='utf-8-sig'))
checks=[]
def check(name,ok):
    assert ok,name
    checks.append(name)
baseline=read('docs/authority-workbench/baseline.json')
for mode in ['registry','demo']:
    now=capture(mode)
    check(mode+' old core rows immutable',legacy_unchanged(baseline[mode],now))
    check(mode+' users/permissions/groups unchanged',all(now[k]==baseline[mode][k] for k in ['profiles','permissions','groups']))
    if mode=='registry':check('real core rows exact unchanged',now['rows']==baseline[mode]['rows'])
real=connect(ROOT/'runtime/registry/registry.sqlite3');demo=connect(ROOT/'runtime/workbench-demo/demo.sqlite3')
for mode,db in [('registry',real),('demo',demo)]:
    check(mode+' integrity',db.execute('PRAGMA integrity_check').fetchone()[0]=='ok')
    for table in ['core_priceline','core_pricerevision','core_reviewdecision','core_pricepublication']:
        check(mode+' zero formal prices '+table,db.execute('SELECT count(*) FROM '+table).fetchone()[0]==0)
check('real 27 originals; demo 18 sources',real.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==27 and demo.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==18)
check('real zero authority confirmation',real.execute("SELECT count(*) FROM core_contractversion WHERE authority_state='confirmed'").fetchone()[0]==0)
check('real zero draft; five old demo drafts',real.execute('SELECT count(*) FROM core_pricedraftrevision').fetchone()[0]==0 and demo.execute('SELECT count(*) FROM core_pricedraftrevision').fetchone()[0]==5)
versions=demo.execute("SELECT v.id,v.version,v.authority_state,v.applicability_confirmed,v.snapshot,c.key FROM core_contractversion v JOIN core_casecluster c ON c.id=v.cluster_id WHERE c.key LIKE 'T10-B3.2-authority-%' ORDER BY c.key,v.version").fetchall()
check('four new browser versions; ten synthetic chain versions',len(versions)==10)
for vid,number,state,applicable,raw,key in versions:
    if number==1:continue
    snapshot=json.loads(raw);content=snapshot['content'];request=content['request']
    check('snapshot digest '+vid,digest(content)==snapshot['sha256'] and digest(request)==content['request_sha256'])
    check('no price approved '+vid,content['price_approved'] is False)
    if number!=5:continue
    check('latest confirmation '+key,state=='confirmed' and applicable==int(key.endswith('-A')))
    check('exactly one authority receipt '+vid,demo.execute('SELECT count(*) FROM core_auditevent WHERE entity_id=? AND operation LIKE ?',(vid,'contract.authority.%')).fetchone()[0]==1)
    for source in request['sources']:
        heads=demo.execute('SELECT r.contract_id,r.state FROM core_documentlinkrevision r WHERE r.occurrence_id=? AND NOT EXISTS(SELECT 1 FROM core_documentlinkrevision n WHERE n.supersedes_id=r.id)',(uuid.UUID(source['occurrence_id']).hex,)).fetchall()
        check('current explicit binding '+source['occurrence_id'],heads==[(vid,'confirmed')])
        check('source proof fingerprint '+source['occurrence_id'],all(digest(p)==source['evidence_sha256'][p['evidence_id']] for s in content['sources'] if s['occurrence_id']==source['occurrence_id'] for p in s['proofs']))
    if key.endswith('-B'):
        for field in ['scope','pricing_mode','validity_from','validity_to','tax_basis','supply_mode']:
            check('missing '+field+' remains unknown',request['observations'][field]=={'value':None,'evidence_id':None,'reason':None})
check('four old plus four new authority events',demo.execute("SELECT count(*) FROM core_auditevent WHERE operation LIKE 'contract.authority.%'").fetchone()[0]==8)
for record in read('data/catalog/input-manifest.json')['records']:
    p=ROOT/record['path'];check('original '+record['id'],p.stat().st_size==record['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==record['sha256'])
for mode,db,folder in [('real',real,'runtime/registry'),('demo',demo,'runtime/workbench-demo')]:
    for rid,sha,size,key in db.execute('SELECT o.registry_id,a.sha256,a.size_bytes,a.storage_key FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id'):
        p=ROOT/folder/'evidence'/key;check(mode+' controlled '+rid,p.stat().st_size==size and hashlib.sha256(p.read_bytes()).hexdigest()==sha)
for path,sha in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():check('frozen '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
active=read('runtime/registry/price-candidates/active.json')
check('real price mapping SHA unchanged',active['sha256']=='e5b4b9eecabb6efefacfb3f39ae8a02fa4cb03bd9b571fdf11be43c7228683e3')
rk=real.execute("SELECT id FROM auth_user WHERE username='RK'").fetchone()[0]
check('RK still 27 view-only grants',real.execute('SELECT count(*) FROM core_sourcegrant WHERE user_id=? AND revoked_at IS NULL',(rk,)).fetchone()[0]==27 and real.execute('SELECT count(*) FROM core_sourcegrant WHERE user_id=? AND can_review=1',(rk,)).fetchone()[0]==0)
for port in [8765,8767]:
    with urlopen(f'http://127.0.0.1:{port}/login/',timeout=8) as response:check('HTTP healthy no-store '+str(port),response.status==200 and 'no-store' in response.headers.get('Cache-Control',''))
real.close();demo.close()
report={'task':'T10-B3.3','checks_passed':len(checks),'checks':checks,'real_sources':27,'real_drafts':0,'real_authority_confirmations':0,
    'demo_sources':18,'new_browser_versions':4,'old_demo_price_drafts_preserved':5,'real_business_rows_unchanged':True,
    'no_new_roles_or_permissions':True,'formal_prices_and_publications':0,'database_access':'SQLite mode=ro','PostgreSQL_executed':False,'business_approval':False}
(OUT/'data-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='checks'}))

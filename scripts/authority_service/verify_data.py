"""Read-only real protection and synthetic authority persistence/receipt verification."""
import hashlib,json,sys,uuid,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(Path(__file__).parent));sys.stdout.reconfigure(encoding='utf8')
from state import capture,legacy_unchanged,connect,digest
OUT=ROOT/'docs/authority-service'
def read(path):return json.loads((ROOT/path).read_text(encoding='utf8'))
checks=[]
def check(name,passed):assert passed,name;checks.append(name)
baseline=read('docs/authority-service/baseline.json')
for mode in ['registry','demo']:
    current=capture(mode);check(mode+' all preexisting core rows unchanged',legacy_unchanged(baseline[mode],current))
    if mode=='registry':check('real entire core domain unchanged',current['rows']==baseline[mode]['rows'])
    check(mode+' profiles/groups unchanged',all(current[k]==baseline[mode][k] for k in ['profiles','groups']))
    if mode=='registry':check('real role assignments unchanged',current['permissions']==baseline[mode]['permissions'])
    else:check('demo preexisting permissions preserved',set(map(tuple,baseline[mode]['permissions']))<=set(map(tuple,current['permissions'])))
real=connect(ROOT/'runtime/registry/registry.sqlite3');demo=connect(ROOT/'runtime/workbench-demo/demo.sqlite3')
for mode,db in [('registry',real),('demo',demo)]:
    check(mode+' permission migration applied',db.execute("SELECT count(*) FROM django_migrations WHERE app='core' AND name='0006_contract_authority_permissions'").fetchone()[0]==1)
    check(mode+' integrity',db.execute('PRAGMA integrity_check').fetchone()[0]=='ok')
    for table in ['core_priceline','core_pricerevision','core_reviewdecision','core_pricepublication']:
        check(mode+' no formal price '+table,db.execute('SELECT count(*) FROM '+table).fetchone()[0]==0)
check('27 real sources',real.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==27)
check('real authority/association confirmations zero',real.execute("SELECT count(*) FROM core_contractversion WHERE authority_state='confirmed'").fetchone()[0]==0 and real.execute("SELECT count(*) FROM core_documentlinkrevision WHERE state='confirmed'").fetchone()[0]==0)
check('real drafts zero; previous five demo drafts preserved',real.execute('SELECT count(*) FROM core_pricedraftrevision').fetchone()[0]==0 and demo.execute('SELECT count(*) FROM core_pricedraftrevision').fetchone()[0]==5)
check('18 demo sources; three new native authority documents',demo.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==18 and demo.execute("SELECT count(*) FROM core_sourceoccurrence WHERE registry_namespace='T10-B3.2-synthetic-authority'").fetchone()[0]==3)
check('four service authority events',demo.execute("SELECT count(*) FROM core_auditevent WHERE operation LIKE 'contract.authority.%'").fetchone()[0]==4)
records=demo.execute("SELECT v.id,v.version,v.supersedes_id,v.authority_state,v.applicability_confirmed,v.snapshot FROM core_contractversion v JOIN core_casecluster c ON c.id=v.cluster_id WHERE c.key LIKE 'T10-B3.2-authority-%' ORDER BY c.key,v.version").fetchall()
check('six authority versions including two initial bases',len(records)==6)
for vid,number,previous,state,applicable,raw in records:
    snapshot=json.loads(raw)
    if number==1:continue
    content=snapshot['content'];request=content['request']
    check('snapshot/request digest '+vid,digest(content)==snapshot['sha256'] and digest(request)==content['request_sha256'])
    check('no price approved '+vid,content['price_approved'] is False and uuid.UUID(content['supersedes_id']).hex==previous)
    receipts=demo.execute('SELECT payload FROM core_auditevent WHERE entity_id=?',(vid,)).fetchall()
    check('actor audit points to immutable snapshot '+vid,sum(json.loads(r[0]).get('snapshot_sha256')==snapshot['sha256'] for r in receipts)==1)
    if state=='confirmed':
        for source in request['sources']:
            heads=demo.execute('SELECT r.contract_id,r.state FROM core_documentlinkrevision r WHERE r.occurrence_id=? AND NOT EXISTS(SELECT 1 FROM core_documentlinkrevision n WHERE n.supersedes_id=r.id)',(uuid.UUID(source['occurrence_id']).hex,)).fetchall()
            check('exact current binding '+source['occurrence_id'],heads==[(vid,'confirmed')])
        check('identity or applicability remains distinct '+vid,applicable==int(request['operation']=='applicability'))
        check('no remaining issues '+vid,content['remaining_issues']==[])
check('only one applicable and one identity-only synthetic confirmation',sum(r[3]=='confirmed' and r[4] for r in records)==1 and sum(r[3]=='confirmed' and not r[4] for r in records)==1)
check('unknown validity retained on identity-only version',demo.execute("SELECT count(*) FROM core_contractversion v JOIN core_casecluster c ON c.id=v.cluster_id WHERE c.key='T10-B3.2-authority-B' AND v.authority_state='confirmed' AND v.applicability_confirmed=0 AND v.validity_from IS NULL AND v.validity_to IS NULL").fetchone()[0]==1)
for record in read('data/catalog/input-manifest.json')['records']:
    path=ROOT/record['path'];check('original '+record['id'],path.stat().st_size==record['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest()==record['sha256'])
for rid,sha,size,key in real.execute('SELECT o.registry_id,a.sha256,a.size_bytes,a.storage_key FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id'):
    path=ROOT/'runtime/registry/evidence'/key;check('real controlled copy '+rid,path.stat().st_size==size and hashlib.sha256(path.read_bytes()).hexdigest()==sha)
for path,sha in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():check('frozen '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
for rid,sha,size,key in demo.execute("SELECT o.registry_id,a.sha256,a.size_bytes,a.storage_key FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id WHERE o.registry_namespace='T10-B3.2-synthetic-authority'"):
    path=ROOT/'runtime/workbench-demo/evidence'/key;check('synthetic controlled copy '+rid,path.stat().st_size==size and hashlib.sha256(path.read_bytes()).hexdigest()==sha)
rk=real.execute("SELECT id FROM auth_user WHERE username='RK'").fetchone()[0]
check('RK 27 view-only grants',real.execute('SELECT count(*) FROM core_sourcegrant WHERE user_id=? AND revoked_at IS NULL',(rk,)).fetchone()[0]==27 and real.execute('SELECT count(*) FROM core_sourcegrant WHERE user_id=? AND can_review=1',(rk,)).fetchone()[0]==0)
active=read('runtime/registry/price-candidates/active.json');check('real price mapping unchanged',active['sha256']==read('docs/pricing/mapping-verification.json')['mapping_sha256'])
packet_path=ROOT/'runtime/registry/price-candidates'/(active['sha256']+'.json');packet=json.loads(packet_path.read_text(encoding='utf8'))
check('real price package intact',hashlib.sha256(packet_path.read_bytes()).hexdigest()==active['sha256'])
check('345/7 unknown/35 differences preserved',len(packet['records'])==345 and sum(r['unit_price_candidate'] is None for r in packet['records'])==7 and sum(r['numeric_difference_count'] for r in packet['records'])==35)
backup=read('docs/authority-service/migration-verification.json');check('pre-migration backup unchanged',hashlib.sha256((ROOT/backup['backup_file']).read_bytes()).hexdigest()==backup['backup_sha256'])
for mode,port in [('registry',8765),('demo',8767)]:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/login/',timeout=15) as response:check(mode+' running no-store',response.status==200 and 'no-store' in response.headers.get('Cache-Control',''))
real.close();demo.close()
report={'task':'T10-B3.2','checks_passed':len(checks),'checks':checks,'real_sources':27,'real_candidates':345,
    'real_authority_confirmations':0,'real_drafts':0,'real_publications':0,'demo_sources':18,
    'synthetic_authority_versions':6,'synthetic_confirmations':2,'applicable_synthetic_versions':1,
    'prior_demo_price_drafts_preserved':5,'formal_prices_and_publications':0,
    'database_access':'SQLite mode=ro; no session/business writes','PostgreSQL_executed':False,'business_approval':False}
(OUT/'data-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='checks'}))

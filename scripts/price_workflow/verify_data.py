"""Read-only real/demonstration protection and usable synthetic reference checks."""
import hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='demo';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth.models import User
from backend.core.models import SourceGrant,PriceRevision,PricePublication,ReviewDecision
from backend.pricing.workflow import reference_state,authorized_price
from backend.pricing.package import load_package
from scripts.authority_service.state import capture,legacy_unchanged,connect
OUT=ROOT/'docs/price-workflow';checks=[]
def read(path):return json.loads((ROOT/path).read_text(encoding='utf-8-sig'))
def check(name,value):
    assert value,name
    checks.append(name)
baseline=read('docs/price-workflow/baseline.json');registry=capture('registry');demo=capture('demo')
check('real core, users, grants, roles exact',registry==baseline['registry'])
check('all old demo core rows exact',legacy_unchanged(baseline['demo'],demo))
old_users={r[0] for r in baseline['demo']['profiles']}
check('old demo account profiles exact',[r for r in demo['profiles'] if r[0] in old_users]==baseline['demo']['profiles'])
for key in ['permissions','groups']:check('old demo '+key+' exact',[r for r in demo[key] if r[0] in old_users]==baseline['demo'][key])
fixture=read('docs/price-workflow/demo-fixture.json');source_ids=set(fixture['source_ids'])
for name in ['demo-second-reviewer','demo-price-approver']:
    user=User.objects.get(username=name)
    check(name+' only synthetic grants',set(map(str,SourceGrant.objects.filter(user=user,revoked_at__isnull=True).values_list('occurrence_id',flat=True)))==source_ids)
    check(name+' no superuser or staff bypass',not user.is_superuser and not user.is_staff)
prices=list(PriceRevision.objects.filter(input_key=fixture['candidate_id']).order_by('revision'))
check('two synthetic revisions and five decisions',len(prices)==2 and ReviewDecision.objects.filter(price__in=prices).count()==5)
check('old reject preserved',prices[0].reviews.get(slot='review_2').outcome=='reject')
pub=PricePublication.objects.get(price=prices[1])
check('publication third distinct person',pub.approver_id not in [pub.review_1.reviewer_id,pub.review_2.reviewer_id])
check('divergence and arbitration preserved',pub.review_1.label_sha256!=pub.review_2.label_sha256 and pub.arbitration.label==pub.review_1.label)
check('120.00 exact E2 reference',pub.price.unit_price_raw=='120.00' and pub.price.source_snapshot['label']['fields']['unit_price_raw']['locator']['cell_range']=='E2')
check('historical reference not settlement',pub.approved_scope['purpose']=='historical_unit_reference' and pub.approved_scope['settlement_approved'] is False)
reader=User.objects.get(username='demo-reader')
check('latest synthetic reference usable by authorized reader',reference_state(reader,authorized_price(reader,prices[1].id))['usable'])
check('old revision not usable',not reference_state(reader,authorized_price(reader,prices[0].id))['usable'])
package=load_package(ROOT/'runtime/workbench-demo/price-candidates');byid={r['id']:r for r in package['records']}
check('five synthetic candidates',len(byid)==5)
old_packages=[]
for path in sorted((ROOT/'runtime/workbench-demo/price-candidates').glob('*.json')):
    if path.name=='active.json':continue
    raw=path.read_bytes();check('immutable demo packet '+path.stem,hashlib.sha256(raw).hexdigest()==path.stem)
    prior=json.loads(raw)
    if len(prior['records'])==4:old_packages.append(prior)
check('old four candidate records preserved',bool(old_packages) and any(all(byid.get(r['id'])==r for r in p['records']) for p in old_packages))
real_packet=load_package(ROOT/'runtime/registry/price-candidates')
real_pointer=read('runtime/registry/price-candidates/active.json')
check('real candidate packet exact',real_pointer['sha256']=='e5b4b9eecabb6efefacfb3f39ae8a02fa4cb03bd9b571fdf11be43c7228683e3')
check('345 real candidates seven unknown 35 numeric differences',len(real_packet['records'])==345 and sum(r['unit_price_candidate'] is None for r in real_packet['records'])==7 and sum(r['numeric_difference_count'] for r in real_packet['records'])==35)
for mode,folder in [('registry','runtime/registry'),('demo','runtime/workbench-demo')]:
    with connect(ROOT/folder/('registry.sqlite3' if mode=='registry' else 'demo.sqlite3')) as db:
        check(mode+' integrity',db.execute('PRAGMA integrity_check').fetchone()[0]=='ok')
        if mode=='registry':
            for table in ['core_priceline','core_pricerevision','core_reviewdecision','core_pricepublication','core_pricedraftrevision']:
                check('real empty '+table,db.execute('SELECT count(*) FROM '+table).fetchone()[0]==0)
        for rid,sha,size,key in db.execute('SELECT o.registry_id,a.sha256,a.size_bytes,a.storage_key FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id'):
            p=ROOT/folder/'evidence'/key;check(mode+' controlled '+rid,p.stat().st_size==size and hashlib.sha256(p.read_bytes()).hexdigest()==sha)
for record in read('data/catalog/input-manifest.json')['records']:
    p=ROOT/record['path'];check('original '+record['id'],p.stat().st_size==record['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==record['sha256'])
for path,sha in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():check('frozen '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
added={t:len(set(rows)-set(baseline['demo']['rows'][t])) for t,rows in demo['rows'].items()}
report={'task':'T10 closing engineering batch','checks_passed':len(checks),'checks':checks,
    'demo_added_rows':{t:n for t,n in added.items() if n},'real_core_and_roles_unchanged':True,
    'old_demo_core_unchanged':True,'real_approved_prices':0,'synthetic_published_references':1,
    'new_infrastructure':0,'human_business_acceptance':False,'PostgreSQL_executed':False,
    'latest_price_id':str(prices[1].id),'published_snapshot_sha256':pub.approved_snapshot_sha256}
(OUT/'data-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='checks'},ensure_ascii=False))

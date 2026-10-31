"""Real registry reads and read-only inspection of synthetic revision persistence."""
import csv,hashlib,json,os,sqlite3,sys,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts/workbench'));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.apps import apps
from django.contrib.auth.models import User
from django.core.serializers.json import DjangoJSONEncoder
from django.db.migrations.recorder import MigrationRecorder
from django.test import Client
from backend.core.models import SourceGrant,AuditEvent,PriceDraftRevision,SourceOccurrence,PricePublication,PriceRevision,ReviewDecision,PriceLine
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage,digest_stream
from backend.pricing.package import load_package
from backend.pricing.access import visible_candidates
from fingerprints import domain_fingerprints,original_fingerprints
OUT=ROOT/'docs/pricing-revisions';checks=[]
def read(p):return json.loads((ROOT/p).read_text(encoding='utf8'))
def check(label,ok):assert ok,label;checks.append(label)
baseline=read('docs/pricing-revisions/real-baseline.json')
data={'grants':list(SourceGrant.objects.order_by('id').values()),'audit':list(AuditEvent.objects.order_by('id').values()),
    'actors':[{'id':u.pk,'name':u.username,'active':u.is_active,'super':u.is_superuser,'staff':u.is_staff,
        'groups':list(u.groups.order_by('pk').values_list('pk',flat=True)),'permissions':list(u.user_permissions.order_by('pk').values_list('pk',flat=True))} for u in User.objects.order_by('pk')]}
scope_sha=hashlib.sha256(json.dumps(data,cls=DjangoJSONEncoder,sort_keys=True,separators=(',',':')).encode()).hexdigest()
check('real roles grants and audit unchanged',scope_sha==baseline['grants_audit_roles_sha256'])
check('13 existing business tables unchanged',domain_fingerprints()==baseline['domain'])
check('27 originals unchanged',original_fingerprints(ROOT)==baseline['originals'])
store=LocalStorage(settings.WORKBENCH_ROOT/'evidence')
for source in SourceOccurrence.objects.select_related('asset'):
    with store.open_verified(source.asset.storage_key,source.asset.sha256,source.asset.size_bytes) as stream:sha,size=digest_stream(stream)
    check('controlled real copy '+source.registry_id,(sha,size)==(source.asset.sha256,source.asset.size_bytes))
for path,sha in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():check('frozen input '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
packet=load_package(settings.WORKBENCH_ROOT/'price-candidates')
check('real mapping unchanged',read('docs/pricing/mapping-verification.json')['mapping_sha256']==read('runtime/registry/price-candidates/active.json')['sha256'])
check('345 real candidates and 7 unknown',len(packet['records'])==345 and sum(r['unit_price_candidate'] is None for r in packet['records'])==7)
check('35 token differences remain',sum(r['numeric_difference_count'] for r in packet['records'])==35)
check('real drafts prices reviews and publications zero',not any(model.objects.exists() for model in [PriceDraftRevision,PriceLine,PriceRevision,ReviewDecision,PricePublication]))
check('new migration applied',MigrationRecorder.Migration.objects.filter(app='core',name='0005_price_draft_revision').exists())
user=User.objects.get(username='RK');check('RK sees 345 under fresh grants',len(visible_candidates(user))==345)
check('RK no draft review permissions',not user.has_perm('core.add_pricedraftrevision') and not SourceGrant.objects.filter(user=user,can_review=True).exists())
client=Client(HTTP_HOST='127.0.0.1');client.force_login(user)
response=client.get('/price-candidates/');check('RK list visible',response.status_code==200 and '345 条结果' in response.content.decode())
for cid in ['F2141-BOQ-r15','F3529-3.84','F2219-BOQ-r35']:
    response=client.get('/price-candidates/'+cid+'/');html=response.content.decode()
    check('RK detail readonly '+cid,response.status_code==200 and '不能编辑、确认字段或批准价格' in html and '更正候选字段</a>' not in html and 'F:\\' not in html and 'F:/' not in html)
    check('RK edit denied '+cid,client.get('/price-candidates/'+cid+'/edit/').status_code==404)
    response=client.get('/price-candidates/'+cid+'/history/');check('RK empty history '+cid,response.status_code==200 and '尚无可查看的人工修订' in response.content.decode())
for mode,port in [('registry',8765),('demo',8767)]:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/login/',timeout=15) as response:check('live no-store '+mode,response.status==200 and 'no-store' in response.headers['Cache-Control'])
demo_root=ROOT/'runtime/workbench-demo';demo=sqlite3.connect('file:'+str(demo_root/'demo.sqlite3').replace('\\','/')+'?mode=ro',uri=True)
check('15 demo sources',demo.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==15)
check('12 legacy demo sources preserved',demo.execute("SELECT count(*) FROM core_sourceoccurrence WHERE registry_namespace='T10-synthetic-demo'").fetchone()[0]==12)
demo_packet=load_package(demo_root/'price-candidates')
check('only 4 synthetic mapped candidates',len(demo_packet['records'])==4 and all(r['source_id'].startswith('DEMOPR') for r in demo_packet['records']))
check('2 synthetic unknown candidates unchanged',sum(r['unit_price_candidate'] is None for r in demo_packet['records'])==2)
revisions=demo.execute('SELECT id,candidate_key,revision,supersedes_id,snapshot,snapshot_sha256,request,request_sha256 FROM core_pricedraftrevision ORDER BY candidate_key,revision').fetchall()
check('5 browser-created synthetic revisions',len(revisions)==5)
for rid,cid,number,previous,raw,sha,request_raw,request_sha in revisions:
    snapshot=json.loads(raw);request=json.loads(request_raw)
    check('snapshot and request digest '+cid+'/'+str(number),canonical_digest(snapshot)==sha and canonical_digest(request)==request_sha)
    check('pending unapproved snapshot '+cid+'/'+str(number),snapshot['business_approved'] is False and snapshot['publishable'] is False and all(f['state'] in ['pending','unknown'] for f in snapshot['fields'].values()))
    check('13 fields preserved '+cid+'/'+str(number),len(snapshot['fields'])==13)
native=[r for r in revisions if r[1]=='DEMOPR01-BOQ-r8']
check('two native revisions link without overwrite',len(native)==2 and native[1][3]==native[0][0] and json.loads(native[0][4])['fields']['unit_price_raw']['value']=='134.63999999999999' and json.loads(native[1][4])['fields']['unit_price_raw']['value']=='134.64')
for cid,expected in [('DEMOPR01-BOQ-r9',None),('DEMOPR02-1.1','10.00'),('DEMOPR03-1.2',None)]:
    snapshot=json.loads(next(r[4] for r in revisions if r[1]==cid))
    check('issue leaves price unchanged '+cid,snapshot['fields']['unit_price_raw']['value']==expected and len(snapshot['notes'])==1)
check('demo draft audit count',demo.execute("SELECT count(*) FROM core_auditevent WHERE operation LIKE 'price.draft.%'").fetchone()[0]==5)
for table in ['core_priceline','core_pricerevision','core_reviewdecision','core_pricepublication']:check('no synthetic formal price '+table,demo.execute('SELECT count(*) FROM '+table).fetchone()[0]==0)
check('demo sqlite integrity',demo.execute('PRAGMA integrity_check').fetchone()[0]=='ok');demo.close()
backup=read('docs/pricing-revisions/migration-verification.json');check('pre-migration backup unchanged',hashlib.sha256((ROOT/backup['backup_file']).read_bytes()).hexdigest()==backup['backup_sha256'])
check('real facts unchanged after reads',domain_fingerprints()==baseline['domain'] and not PriceDraftRevision.objects.exists())
models=list(apps.get_app_config('core').get_models());field_rows=[]
for model in models:
    for field in [*model._meta.fields,*model._meta.many_to_many]:field_rows.append({'entity':model.__name__,'field':field.name,'type':field.get_internal_type(),'null':field.null,'target':field.related_model._meta.label if field.is_relation else ''})
with (OUT/'schema-fields.csv').open('w',encoding='utf-8-sig',newline='') as file:
    writer=csv.DictWriter(file,fieldnames=['entity','field','type','null','target']);writer.writeheader();writer.writerows(field_rows)
report={'task':'T10-B2','checks_passed':len(checks),'checks':checks,'core_models':len(models),'documented_fields_including_m2m':len(field_rows),'new_models':1,
    'real_sources':27,'real_candidates':345,'real_unknown_prices':7,'real_numeric_differences':35,'real_drafts':0,'real_publications':0,
    'demo_sources':15,'demo_candidates':4,'browser_created_synthetic_revisions':5,'demo_publications':0,
    'real_business_roles_grants_originals_copies_frozen_inputs_unchanged':True,'PostgreSQL_executed':False,'business_approval':False}
(OUT/'data-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='checks'}))

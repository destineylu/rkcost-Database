"""Core-flow evidence assessment. Reads current data; writes derived reports only."""
import csv,hashlib,json,os,sys,time
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth.models import User
from django.test import RequestFactory
from backend.core.models import ContractVersion,SourceOccurrence,Evidence
from backend.catalog.authority import version_sources
from backend.ingestion.parsers import REJECTED_VERSIONS
from backend.pricing.package import load_package
from backend.workbench.services import visible_rows
from backend.workbench import price_views,authority_views,views
from scripts.authority_service.state import capture,connect
OUT=ROOT/'docs/core-flow';checks=[]
def read(p):return json.loads((ROOT/p).read_text(encoding='utf-8-sig'))
def write(name,data):(OUT/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def check(name,value):
    assert value,name
    checks.append(name)
baseline=read('docs/core-flow/baseline.json');actor=User.objects.get(username='RK')
packet=load_package(ROOT/'runtime/registry/price-candidates');rows=packet['records']
check('345 candidates; 110 native; 235 scanned',len(rows)==345 and Counter(r['text_kind'] for r in rows)=={'original_saved_excel_cells':110,'visual_summary_not_verbatim':235})
check('7 unknown prices and 35 numeric differences retained',sum(r['unit_price_candidate'] is None for r in rows)==7 and sum(r['numeric_difference_count'] for r in rows)==35)
check('no candidate declares approved or publishable',all(not r['business_approved'] and not r['publishable'] for r in rows))
case_stats=[]
for key in sorted({r['association']['cluster_key'] for r in rows}):
    subset=[r for r in rows if r['association']['cluster_key']==key]
    case_stats.append({'case':key,'rows':len(subset),'native':sum(r['text_kind']=='original_saved_excel_cells' for r in subset),
        'scan':sum(r['text_kind']=='visual_summary_not_verbatim' for r in subset),'unknown_prices':sum(r['unit_price_candidate'] is None for r in subset),
        'numeric_differences':sum(r['numeric_difference_count'] for r in subset),'rows_with_numeric_differences':sum(r['numeric_difference_count']>0 for r in subset),
        'independent_scan_field_gaps':sum(f['status']=='scan_field_evidence_missing' for r in subset for f in r['fields']),
        'source_ids':sorted({r['source_id'] for r in subset}),'gaps':dict(Counter(g for r in subset for g in r['gaps']))})
write('case-assessment.json',case_stats)
field_gaps=[]
for r in rows:
    for f in r['fields']:
        if not f['issues']:continue
        field_gaps.append({'case':r['association']['cluster_key'],'candidate_id':r['id'],'source_id':r['source_id'],'field':f['key'],
            'candidate_text':f['candidate_text'],'source_text':f['source_text'],'locator':json.dumps(f['locator'],ensure_ascii=False,separators=(',',':')),
            'source_sha256':r['source_sha256'],'evidence_id':f['evidence_id'] or '',
            'category':'资料不足' if f['status']=='scan_field_evidence_missing' else '人工决议',
            'issues':' | '.join(f['issues']),'next_action':'逐字段对照具体原文，填写决议；不能自动填价、舍入或视为已批准','owner':'待指定'})
with (OUT/'field-gaps.csv').open('w',encoding='utf-8-sig',newline='') as stream:
    writer=csv.DictWriter(stream,fieldnames=list(field_gaps[0]));writer.writeheader();writer.writerows(field_gaps)
with (ROOT/'docs/data/missing-evidence.csv').open(encoding='utf-8-sig',newline='') as stream:
    original_issues=list(csv.DictReader(stream))
write('business-gaps.json',{'source':'docs/data/missing-evidence.csv','count':len(original_issues),'items':original_issues,
    'new_business_decisions':0,'owners_not_inferred':True})
capacity=[];heads=visible_rows(actor)
for version in ContractVersion.objects.select_related('cluster','primary_evidence__occurrence__asset').order_by('cluster__key','version'):
    ids=version_sources(version)|{r.occurrence_id for r in heads if r.cluster_id==version.cluster_id}
    sources=[]
    for source in SourceOccurrence.objects.filter(pk__in=ids).order_by('registry_id'):
        own=Evidence.objects.filter(occurrence=source).exclude(extraction_version__in=REJECTED_VERSIONS)
        count=sum(p.locator['kind']!='file' for p in own)
        sources.append({'source_id':source.registry_id,'specific_evidence_count':count,'exceeds_100':count>100})
    capacity.append({'case':version.cluster.key,'version':version.version,'source_count':len(ids),'sources':sources,
        'exceeds_current_edit_capacity':len(ids)>20 or any(s['exceeds_100'] for s in sources),
        'RK_readonly':True,'measurement':'read-only count using the same package/source/parser filters as current form; not a real edit permission grant'})
write('capacity.json',capacity)
samples=[]
for cid in ['F2141-BOQ-r15','F3529-3.84','F2219-BOQ-r35','F3529-3.188']:
    r=next(r for r in rows if r['id']==cid)
    samples.append({k:r[k] for k in ['id','source_id','source_sha256','association','name_candidate','unit_price_candidate','row_locator','fields','gaps']})
write('trace-samples.json',samples)
timings=[];factory=RequestFactory()
native=next(r for r in rows if r['id']=='F2141-BOQ-r15');contract_id=native['association']['contract_id']
for path,fn,kwargs in [('/price-candidates/',price_views.candidates,{}),('/price-candidates/F2141-BOQ-r15/',price_views.candidate_detail,{'candidate_id':'F2141-BOQ-r15'}),
    ('/price-candidates/F3529-3.84/',price_views.candidate_detail,{'candidate_id':'F3529-3.84'}),
    ('/documents/'+native['association']['revision_id']+'/',views.detail,{'revision_id':native['association']['revision_id']}),
    ('/contracts/'+contract_id+'/',authority_views.detail,{'version_id':contract_id})]:
    request=factory.get(path,HTTP_HOST='127.0.0.1');request.user=actor
    started=time.perf_counter();response=fn(request,**kwargs);elapsed=time.perf_counter()-started
    check('readonly core rendering '+path,response.status_code==200)
    timings.append({'path':path,'milliseconds':round(elapsed*1000,2),'html_bytes':len(response.content),'status':response.status_code})
write('render-timings.json',{'method':'single RequestFactory view+template invocation per page, local RK grants; no login/session writes, browser image rendering/network excluded',
    'not_a_load_or_user_efficiency_test':True,'measurements':timings})
for mode in ['registry','demo']:
    check(mode+' all core facts and roles unchanged',capture(mode)==baseline[mode])
    db=connect(ROOT/('runtime/registry/registry.sqlite3' if mode=='registry' else 'runtime/workbench-demo/demo.sqlite3'))
    check(mode+' database integrity',db.execute('PRAGMA integrity_check').fetchone()[0]=='ok')
    for table in ['core_priceline','core_pricerevision','core_reviewdecision','core_pricepublication']:
        check(mode+' zero formal prices '+table,db.execute('SELECT count(*) FROM '+table).fetchone()[0]==0)
    folder='runtime/registry' if mode=='registry' else 'runtime/workbench-demo'
    for rid,sha,size,key in db.execute('SELECT o.registry_id,a.sha256,a.size_bytes,a.storage_key FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id'):
        p=ROOT/folder/'evidence'/key;check(mode+' controlled '+rid,p.stat().st_size==size and hashlib.sha256(p.read_bytes()).hexdigest()==sha)
    db.close()
for r in read('data/catalog/input-manifest.json')['records']:
    p=ROOT/r['path'];check('original '+r['id'],p.stat().st_size==r['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==r['sha256'])
for p,sha in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():check('frozen '+p,hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==sha)
report={'task':'T10-B3.4','checks_passed':len(checks),'checks':checks,'core_and_roles_unchanged_in_both_environments':True,
    'field_gap_rows':len(field_gaps),'independent_scan_field_gaps':sum(c['independent_scan_field_gaps'] for c in case_stats),
    'real_cases_exceeding_current_edit_capacity':sum(c['exceeds_current_edit_capacity'] for c in capacity),
    'real_approved_prices':0,'new_infrastructure':0,'new_business_decisions':0,'user_acceptance':False,'PostgreSQL_executed':False}
write('data-verification.json',report);print(json.dumps({k:v for k,v in report.items() if k!='checks'}));print(json.dumps(case_stats,ensure_ascii=False));print(json.dumps(timings))

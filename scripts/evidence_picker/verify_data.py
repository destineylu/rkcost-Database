"""C0 read-only coverage/protection; does not grant RK review rights."""
import hashlib,json,os,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth.models import User
from django.test import RequestFactory
from backend.core.models import ContractVersion,SourceOccurrence,Evidence
from backend.catalog.authority import version_sources,proof_manifest
from backend.core.validation import canonical_digest
from backend.ingestion.parsers import REJECTED_VERSIONS
from backend.pricing.package import load_package
from backend.workbench import authority_views as ui
from backend.workbench.services import visible_rows,evidence_order,evidence_projection
from scripts.authority_service.state import capture,legacy_unchanged,connect
OUT=ROOT/'docs/evidence-picker';checks=[]
def read(path):return json.loads((ROOT/path).read_text(encoding='utf-8-sig'))
def check(name,value):
    assert value,name
    checks.append(name)
baseline=read('docs/evidence-picker/baseline.json');demo= capture('demo');registry=capture('registry')
check('real core and grants and roles exact',registry==baseline['registry'])
check('all old demo core rows exact',legacy_unchanged(baseline['demo'],demo))
check('browser filter writes no demo core rows',demo==read('docs/evidence-picker/demo-browser-baseline.json'))
for key in ['profiles','permissions','groups']:check('demo unchanged '+key,demo[key]==baseline['demo'][key])
added={t:len(set(rows)-set(baseline['demo']['rows'][t])) for t,rows in demo['rows'].items()}
check('one synthetic source and candidate; two new synthetic grants',added['core_sourceoccurrence']==1 and added['core_contractversion']==1 and added['core_sourcegrant']==2)
actor=User.objects.get(username='RK');heads=visible_rows(actor);coverage=[];factory=RequestFactory()
for version in ContractVersion.objects.select_related('cluster','primary_evidence__occurrence__asset').order_by('cluster__key'):
    ids=version_sources(version)|{r.occurrence_id for r in heads if r.cluster_id==version.cluster_id}
    manifests=[];own_by_source={}
    for source in SourceOccurrence.objects.filter(pk__in=ids).order_by('registry_id'):
        own=sorted((p for p in Evidence.objects.filter(occurrence=source).exclude(extraction_version__in=REJECTED_VERSIONS).select_related('occurrence__asset') if p.locator['kind']!='file'),key=evidence_order)
        own_by_source[source.registry_id]=own
        manifests.extend({'id':str(p.id),'occurrence_id':str(source.id),'sha256':canonical_digest(proof_manifest(p)),
            'label':source.registry_id+' · '+evidence_projection(p)['position'],'position':evidence_projection(p)['position']} for p in own)
    large=[]
    for sid,own in own_by_source.items():
        if len(own)<=100:continue
        target=own[119] if len(own)>=120 else own[100]
        data={'proof_source':str(target.occurrence_id),'proof_position':evidence_projection(target)['position'],'proof_q':'','proof_page':'1'}
        started=time.perf_counter();picker=ui.evidence_picker({'proofs':manifests},data)
        check(version.cluster.key+' locate beyond 100 '+sid,str(target.id) in {p['id'] for p in picker['page']})
        check(version.cluster.key+' full choice membership '+sid,picker['total']==len(manifests) and len(picker['page'])<=25)
        large.append({'source':sid,'specific_evidence':len(own),'target_index':own.index(target)+1,'target_id':str(target.id),
            'position':evidence_projection(target)['position'],'matched':picker['page'].paginator.count,'projection_ms':round((time.perf_counter()-started)*1000,2)})
    request=factory.get('/contracts/'+str(version.id)+'/review/',HTTP_HOST='127.0.0.1');request.user=actor
    check('RK review unavailable '+version.cluster.key,ui.review(request,version.id).status_code==404)
    coverage.append({'case':version.cluster.key,'sources':len(ids),'specific_evidence':len(manifests),'large_sources':large,
        'method':'readonly projection using RK-visible source membership; not a privileged real form or business confirmation'})
check('three real packages covered',len(coverage)==3 and all(c['large_sources'] for c in coverage))
packet=load_package(ROOT/'runtime/registry/price-candidates')
check('345 candidates seven unknown and 35 differences retained',len(packet['records'])==345 and sum(r['unit_price_candidate'] is None for r in packet['records'])==7 and sum(r['numeric_difference_count'] for r in packet['records'])==35)
for mode,folder in [('registry','runtime/registry'),('demo','runtime/workbench-demo')]:
    with connect(ROOT/folder/('registry.sqlite3' if mode=='registry' else 'demo.sqlite3')) as db:
        check(mode+' integrity',db.execute('PRAGMA integrity_check').fetchone()[0]=='ok')
        for table in ['core_priceline','core_pricerevision','core_reviewdecision','core_pricepublication']:
            check(mode+' no formal prices '+table,db.execute('SELECT count(*) FROM '+table).fetchone()[0]==0)
        for rid,sha,size,key in db.execute('SELECT o.registry_id,a.sha256,a.size_bytes,a.storage_key FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id'):
            p=ROOT/folder/'evidence'/key;check(mode+' controlled '+rid,p.stat().st_size==size and hashlib.sha256(p.read_bytes()).hexdigest()==sha)
for record in read('data/catalog/input-manifest.json')['records']:
    p=ROOT/record['path'];check('original '+record['id'],p.stat().st_size==record['bytes'] and hashlib.sha256(p.read_bytes()).hexdigest()==record['sha256'])
for name,sha in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():check('frozen '+name,hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==sha)
report={'task':'T10-C0','checks_passed':len(checks),'checks':checks,'coverage':coverage,'demo_added_rows':{t:n for t,n in added.items() if n},
    'real_core_and_roles_unchanged':True,'old_demo_core_unchanged':True,'browser_browsing_core_writes':0,
    'real_approved_prices':0,'new_infrastructure':0,'user_acceptance':False,'privileged_real_edit_tested':False}
(OUT/'data-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k not in ['checks','coverage']},ensure_ascii=False))
print(json.dumps(coverage,ensure_ascii=False))

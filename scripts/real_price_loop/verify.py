"""Focused loop verification on a private copy of REAL data, never production approval."""
import copy,hashlib,json,os,shutil,sqlite3,sys,tempfile,uuid,zipfile,posixpath
from pathlib import Path
from contextlib import closing,ExitStack
from xml.etree import ElementTree as ET
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT));os.environ['WORKBENCH_MODE']='registry'
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.conf import settings
from django.db import connections
from django.test import Client,override_settings
from django.test.utils import setup_test_environment
from django.contrib.auth import get_user_model
from backend.core.models import PriceDraftRevision,AuditEvent,PriceRevision,ReviewDecision,PricePublication,SourceOccurrence,Evidence
from backend.pricing.real_loop import CANDIDATE,REVIEW_FIELDS,CORE_FIELDS
from scripts.authority_service.state import capture,legacy_unchanged

OUT=ROOT/'docs/real-price-loop-1';checks=[]
def check(name,result):
    assert result,name
    checks.append({'check':name,'passed':True})
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

real_before=capture('registry');demo_before=capture('demo')
selected=json.loads((OUT/'selected-candidate.json').read_text(encoding='utf-8'))
baseline=json.loads((OUT/'baseline.json').read_text(encoding='utf-8'))
sources=list(SourceOccurrence.objects.select_related('asset'))
source_hashes={str(s.id):sha(ROOT/s.original_path) for s in sources}
check('27 original real files match registered SHA',len(sources)==27 and all(source_hashes[str(s.id)]==s.asset.sha256 for s in sources))
frozen=json.loads((ROOT/'docs/catalog/pilot-verification.json').read_text(encoding='utf-8'))['frozen_input_sha256']
check('six frozen inputs unchanged',all(sha(ROOT/p)==v for p,v in frozen.items()))

# Independent read-only XML check of original file, not of the candidate package.
row=Evidence.objects.select_related('occurrence').get(pk=selected['review_fields']['unit_price_raw']['evidence_id'])
ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
with zipfile.ZipFile(ROOT/row.occurrence.original_path) as book:
    strings=[''.join(si.itertext()) for si in ET.fromstring(book.read('xl/sharedStrings.xml')).findall('s:si',ns)]
    sheet=next(s for s in ET.fromstring(book.read('xl/workbook.xml')).findall('s:sheets/s:sheet',ns) if s.attrib['name']==row.locator['worksheet'])
    rid=sheet.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']
    target=next(r.attrib['Target'] for r in ET.fromstring(book.read('xl/_rels/workbook.xml.rels')) if r.attrib['Id']==rid)
    path=target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl',target))
    original={}
    for cell in ET.fromstring(book.read(path)).findall('.//s:row[@r="9"]/s:c',ns):
        raw=cell.findtext('s:v',default='',namespaces=ns)
        original[cell.attrib['r']]=strings[int(raw)] if cell.get('t')=='s' else raw
    mapping={'name':'C9','specification':'D9','unit_raw':'E9','quantity_raw':'F9','unit_price_raw':'G9','amount_raw':'H9'}
    check('original C9-H9 equals all six selected native fields',all(original[cell]==selected['native_fields'][key] for key,cell in mapping.items()))

setup_test_environment()
with tempfile.TemporaryDirectory(prefix='rk-real-price-loop-1-') as folder,ExitStack() as cleanup:
    cleanup.callback(connections.close_all)
    temp=Path(folder);dbpath=temp/'registry.sqlite3'
    with closing(sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')) as source,closing(sqlite3.connect(dbpath)) as target:source.backup(target)
    shutil.copytree(ROOT/'runtime/registry/price-candidates',temp/'price-candidates')
    for source in sources:
        original_key=source.asset.storage_key
        destination=temp/'evidence'/original_key;destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/'runtime/registry/evidence'/original_key,destination)
    connections.close_all()
    connection=connections['default'];connection.settings_dict['NAME']=dbpath
    settings.DATABASES['default']['NAME']=dbpath
    with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        User=get_user_model();rk=User.objects.get(username='RK');client=Client(enforce_csrf_checks=True);client.force_login(rk)
        url='/price-candidates/'+CANDIDATE+'/human-review/'
        page=client.get(url);check('real-material review GET with existing sessions works',page.status_code==200)
        ctx=page.context
        form={'base_sha256':ctx['base_sha256'],'expected_revision_id':ctx['expected_revision_id'],
            'idempotency_key':str(uuid.uuid4()),'csrfmiddlewaretoken':client.cookies[settings.CSRF_COOKIE_NAME].value,
            'reason':'隔离真实副本的程序提交验证，不是生产人工业务确认。','unresolved':ctx['unresolved'],'human_checked':'yes'}
        for item in ctx['fields']:
            key=item['key'];form.update({key+'_value':item['value'] or '',key+'_state':'confirmed' if key in CORE_FIELDS or key=='zone_candidate' else 'unknown',
                key+'_proof':item['evidence_id'] or '',key+'_reason':item['reason']})
        start=PriceDraftRevision.objects.count();start_audit=AuditEvent.objects.count()
        def rejected(name,changes,status):
            response=client.post(url,{**form,**changes})
            check(name,response.status_code==status and PriceDraftRevision.objects.count()==start and AuditEvent.objects.count()==start_audit)
        rejected('CSRF missing rejected',{'csrfmiddlewaretoken':''},403)
        rejected('human attestation missing rejected',{'human_checked':''},400)
        rejected('unexplained price correction rejected',{'unit_price_raw_value':'15'},400)
        rejected('unsupported precision rejected',{'unit_price_raw_value':'14.16000000001','unit_price_raw_reason':'测试精度'},400)
        rejected('wrong cell source rejected',{'unit_price_raw_proof':selected['review_fields']['project_contract']['evidence_id']},400)
        rejected('missing confirmed price rejected',{'unit_price_raw_value':''},400)
        rejected('stale source fingerprint rejected',{'base_sha256':'0'*64},409)
        rejected('stale revision rejected',{'expected_revision_id':str(uuid.uuid4())},409)
        check('second candidate unavailable',client.get('/price-candidates/F2141-BOQ-r10/human-review/').status_code==404)
        other=Client();other.force_login(User.objects.get(username='system-t07-private-parser'))
        check('unassigned actor unavailable',other.get(url).status_code==404)
        evidence_url='/evidence/'+selected['review_fields']['unit_price_raw']['evidence_id']+'/'
        check('original evidence accessible',client.get(evidence_url).status_code==200)
        download=client.get(evidence_url+'download/')
        check('download bytes match REAL original SHA',download.status_code==200 and hashlib.sha256(b''.join(download.streaming_content)).hexdigest()==selected['source_sha256'])
        response=client.post(url,form)
        check('save confirmed original facts using real fields',response.status_code==302)
        saved=PriceDraftRevision.objects.filter(candidate_key=CANDIDATE).latest('revision')
        meta=saved.snapshot['real_review']
        check('immutable second revision, actor, time, original and supersedes',saved.revision==2 and saved.actor_id==rk.id and bool(saved.created_at) and str(saved.supersedes_id)==selected['revision_id'] and saved.snapshot['origin']==saved.supersedes.snapshot['origin'])
        check('unknown tax/supply/currency/date/measurement retained',all(meta['fields'][k]['state']=='unknown' and meta['fields'][k]['value'] is None for k in ['tax_basis','supply_mode','currency','business_date','measurement_basis']) and len(meta['unresolved'])>=6)
        check('confirmation is not publication or settlement',meta['status']=='HUMAN_CONFIRMED' and not meta['historical_reference_ready'] and not meta['settlement_approved'] and PricePublication.objects.count()==PriceRevision.objects.count()==ReviewDecision.objects.count()==0)
        check('save and audit each increment one',PriceDraftRevision.objects.count()==start+1 and AuditEvent.objects.count()==start_audit+1)
        again=client.post(url,form)
        check('identical replay creates no duplicate',again.status_code==302 and PriceDraftRevision.objects.count()==start+1 and AuditEvent.objects.count()==start_audit+1)
        check('stale alternate request refused',client.post(url,{**form,'idempotency_key':str(uuid.uuid4())}).status_code==409)
        fresh=Client();fresh.force_login(User.objects.get(username='RK'))
        reopened=fresh.get(url)
        check('new session requery exposes saved result, old and new decisions',reopened.status_code==200 and reopened.context['current']['status']=='HUMAN_CONFIRMED' and len(reopened.context['history'])==2 and reopened.context['history'][0]['before']['fields']['unit_price_raw']['state']=='needs_review')
        check('existing candidate and draft history still accessible',fresh.get('/price-candidates/'+CANDIDATE+'/').status_code==200 and fresh.get('/price-candidates/'+CANDIDATE+'/history/').status_code==200)
        # Uncertainty is a real save result, not forced to confirmation.
        incomplete={**form,'idempotency_key':str(uuid.uuid4()),'expected_revision_id':str(saved.id),'project_contract_state':'needs_review'}
        check('unresolved core fact saves NEEDS_REVIEW',client.post(url,incomplete).status_code==302 and PriceDraftRevision.objects.filter(candidate_key=CANDIDATE).latest('revision').snapshot['real_review']['status']=='NEEDS_REVIEW')
    connections.close_all()

check('tests did not modify real DB',capture('registry')==real_before)
check('tests did not modify demo DB',capture('demo')==demo_before)
check('preexisting real rows unchanged',legacy_unchanged(baseline['registry'],real_before))
new_rows={table:sorted(set(rows)-set(baseline['registry']['rows'][table])) for table,rows in real_before['rows'].items() if set(rows)-set(baseline['registry']['rows'][table])}
check('production only one prepared draft and its audit added',set(new_rows)=={'core_pricedraftrevision','core_auditevent'} and all(len(ids)==1 for ids in new_rows.values()))
check('production profiles, permissions and groups unchanged',all(real_before[k]==baseline['registry'][k] for k in ['profiles','permissions','groups']))
check('demo unchanged from preparation baseline',demo_before==baseline['demo'])
check('all original files still unchanged',all(sha(ROOT/s.original_path)==source_hashes[str(s.id)] for s in sources))
check('all 27 controlled evidence copies unchanged',all(sha(ROOT/'runtime/registry/evidence'/s.asset.storage_key)==s.asset.sha256 for s in sources))
report={'scope':'private temporary SQLite copy of real registry and real source files; NOT demo, NOT production human approval',
    'candidate':CANDIDATE,'checks':checks,'passed':len(checks),'production_state':'AWAITING_HUMAN_REVIEW',
    'production_human_confirmation':False,'new_production_rows':new_rows,'original_cells':original,
    'test_settings':'existing backend.settings_workbench with sessions; private database only',
    'reported_full_suite_issue':'319 tests / 131 errors (audit); not rerun or globally repaired; did not block this loop'}
(OUT/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_state':report['production_state'],'production_human_confirmation':False},ensure_ascii=False))

"""Two real specimens, isolated form save/requery; no production human decisions."""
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
from backend.core.models import PriceDraftRevision,AuditEvent,PriceRevision,PricePublication,ReviewDecision,SourceOccurrence
from backend.pricing.real_loop import CANDIDATE,STEP2_CANDIDATES,CORE_FIELDS
from backend.pricing.drafts import checked_snapshot
from backend.core.validation import canonical_digest
from scripts.authority_service.state import capture,legacy_unchanged

OUT=ROOT/'docs/real-price-step-2';checks=[];results=[]
prepared=json.loads((OUT/'prepared.json').read_text(encoding='utf-8'))
before=json.loads((OUT/'baseline.json').read_text(encoding='utf-8'))
source_before=json.loads((OUT/'source-baseline.json').read_text(encoding='utf-8'))
real_before=capture('registry');demo_before=capture('demo')
def check(name,result):
    assert result,name
    checks.append({'check':name,'passed':True})
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

check('all old real rows including RK first-loop decisions unchanged',legacy_unchanged(before['registry'],real_before))
check('exactly two prepared drafts and two audits added',all(len(set(real_before['rows'][t])-set(before['registry']['rows'][t]))==2 for t in ['core_pricedraftrevision','core_auditevent']) and all(real_before['rows'][t]==rows for t,rows in before['registry']['rows'].items() if t not in ['core_pricedraftrevision','core_auditevent']))
sources=list(SourceOccurrence.objects.select_related('asset'))
check('27 original real files unchanged',len(sources)==27 and all(sha(source_before[str(s.id)]['original_path'])==source_before[str(s.id)]['original_sha256']==s.asset.sha256 for s in sources))
check('27 controlled copies still match originals',all(sha(ROOT/'runtime/registry/evidence'/s.asset.storage_key)==s.asset.sha256 for s in sources))
frozen=json.loads((ROOT/'docs/catalog/pilot-verification.json').read_text(encoding='utf-8'))['frozen_input_sha256']
check('six frozen source inputs unchanged',all(sha(ROOT/p)==v for p,v in frozen.items()))
package_hashes={str(p.relative_to(ROOT/'runtime/registry/price-candidates')):sha(p) for p in (ROOT/'runtime/registry/price-candidates').rglob('*') if p.is_file()}
ns={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'};originals={}
for sample in prepared:
    packet=sample['origin'];source=next(s for s in sources if str(s.id)==packet['occurrence_id'])
    with zipfile.ZipFile(ROOT/source.original_path) as book:
        strings=[''.join(si.itertext()) for si in ET.fromstring(book.read('xl/sharedStrings.xml')).findall('s:si',ns)]
        sheet=next(s for s in ET.fromstring(book.read('xl/workbook.xml')).findall('s:sheets/s:sheet',ns) if s.attrib['name']==packet['row_locator']['worksheet'])
        rid=sheet.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']
        target=next(r.attrib['Target'] for r in ET.fromstring(book.read('xl/_rels/workbook.xml.rels')) if r.attrib['Id']==rid)
        path=target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl',target))
        cells={}
        for cell in ET.fromstring(book.read(path)).findall('.//s:c',ns):
            value=cell.find('s:v',ns)
            raw=value.text if value is not None else None
            cells[cell.attrib['r']]=strings[int(raw)] if cell.get('t')=='s' and raw is not None else raw
        originals[packet['id']]={f['key']:cells.get(f['locator']['cell_range']) for f in packet['fields']}
        check(packet['id']+' original six XML cell values match verbatim',all(cells.get(f['locator']['cell_range'])==f['source_text'] for f in packet['fields']))

setup_test_environment()
with tempfile.TemporaryDirectory(prefix='rk-real-price-step-2-') as folder,ExitStack() as cleanup:
    cleanup.callback(connections.close_all);temp=Path(folder);dbpath=temp/'registry.sqlite3'
    with closing(sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')) as db,closing(sqlite3.connect(dbpath)) as target:db.backup(target)
    shutil.copytree(ROOT/'runtime/registry/price-candidates',temp/'price-candidates')
    for source in sources:
        dest=temp/'evidence'/source.asset.storage_key;dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(ROOT/'runtime/registry/evidence'/source.asset.storage_key,dest)
    connections.close_all();connections['default'].settings_dict['NAME']=dbpath;settings.DATABASES['default']['NAME']=dbpath
    with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        User=get_user_model();rk=User.objects.get(username='RK');client=Client(enforce_csrf_checks=True);client.force_login(rk)
        first_records=list(PriceDraftRevision.objects.filter(candidate_key=CANDIDATE).values_list('id','snapshot_sha256'))
        forms={}
        for sample in prepared:
            key=sample['candidate'];url='/price-candidates/'+key+'/human-review/'
            page=client.get(url);ctx=page.context;body=page.content.decode()
            check(key+' GET correct candidate and contract',page.status_code==200 and ctx['current']['candidate_id']==key and ctx['current']['baseline']['contract']['id']==sample['origin']['association']['contract_id'])
            check(key+' dynamic name, file and position shown',all(t in body for t in [sample['origin']['filename'],sample['origin']['name_candidate'],sample['origin']['row_locator']['cell_range']]))
            check(key+' all 16 fields editable',len(ctx['fields'])==16)
            if key=='F2146-BOQ-r12':
                check('HVAC empty specification remains unknown with no invented pointer',ctx['current']['fields']['specification']=={'value':None,'state':'unknown','evidence_id':None,'locator':{},'reason':''})
                check('HVAC old excerpt and long source token displayed separately','142.11000000000001' in body and '142.11' in body and next(f for f in ctx['fields'] if f['key']=='unit_price_raw')['difference'])
            for proof in ctx['proofs']:
                evidence='/evidence/'+proof['id']+'/'
                check(key+' proof accessible '+proof['id'],client.get(evidence).status_code==200)
            rowproof=sample['origin']['source_evidence_id']
            response=client.get('/evidence/'+rowproof+'/download/')
            check(key+' original download exact SHA',response.status_code==200 and hashlib.sha256(b''.join(response.streaming_content)).hexdigest()==sample['origin']['source_sha256'])
            form={'base_sha256':ctx['base_sha256'],'expected_revision_id':ctx['expected_revision_id'],
                'idempotency_key':str(uuid.uuid4()),'csrfmiddlewaretoken':client.cookies[settings.CSRF_COOKIE_NAME].value,
                'reason':'程序在隔离真实副本验证字段保存，不是生产真人判断。','human_checked':'yes','unresolved':ctx['unresolved']}
            for field in ctx['fields']:
                name=field['key'];state='confirmed' if name in CORE_FIELDS or name=='zone_candidate' else 'unknown'
                if field['value'] is None:state='unknown'
                if key=='F2146-BOQ-r12' and name=='unit_price_raw':state='needs_review'
                form.update({name+'_value':field['value'] or '',name+'_state':state,name+'_proof':field['evidence_id'] or '',name+'_reason':field['reason']})
            forms[key]=(url,form)
        for sample in prepared:
            key=sample['candidate'];url,form=forms[key]
            initial_drafts=PriceDraftRevision.objects.count();initial_audits=AuditEvent.objects.count()
            other=next(k for k in STEP2_CANDIDATES if k!=key)
            protected=list(PriceDraftRevision.objects.filter(candidate_key=other).values_list('id','snapshot_sha256'))
            response=client.post(url,{**form,'human_checked':''})
            check(key+' human attestation required',response.status_code==400 and PriceDraftRevision.objects.count()==initial_drafts)
            cross=prepared[0 if key==STEP2_CANDIDATES[1] else 1]['review']['fields']['project_contract']['evidence_id']
            response=client.post(url,{**form,'project_contract_proof':cross})
            check(key+' other contract evidence refused',response.status_code==400 and PriceDraftRevision.objects.count()==initial_drafts)
            if key=='F2146-BOQ-r12':
                response=client.post(url,{**form,'unit_price_raw_value':'142.11'})
                check('numeric difference cannot be silently rounded even in pending state',response.status_code==400 and PriceDraftRevision.objects.count()==initial_drafts)
                response=client.post(url,{**form,'unit_price_raw_state':'confirmed'})
                check('overprecision token cannot be confirmed as business number',response.status_code==400 and PriceDraftRevision.objects.count()==initial_drafts)
            response=client.post(url,form)
            check(key+' actual form save and atomic audit',response.status_code==302 and PriceDraftRevision.objects.count()==initial_drafts+1 and AuditEvent.objects.count()==initial_audits+1)
            saved=PriceDraftRevision.objects.filter(candidate_key=key).latest('revision');meta=checked_snapshot(saved)['real_review']
            expected='HUMAN_CONFIRMED' if key=='F2218-BOQ-r9' else 'NEEDS_REVIEW'
            check(key+' expected state, actor and unchanged original',meta['status']==expected and saved.actor_id==rk.id and bool(saved.created_at) and saved.snapshot['origin']==sample['origin'] and str(saved.supersedes_id)==sample['revision_id'])
            check(key+' unknown context fields not filled',all(meta['fields'][k]['value'] is None and meta['fields'][k]['state']=='unknown' for k in ['currency','tax_basis','supply_mode','measurement_basis','business_date']))
            check(key+' other selected candidate not affected',list(PriceDraftRevision.objects.filter(candidate_key=other).values_list('id','snapshot_sha256'))==protected)
            replay=client.post(url,form)
            check(key+' replay creates no new revision',replay.status_code==302 and PriceDraftRevision.objects.count()==initial_drafts+1 and AuditEvent.objects.count()==initial_audits+1)
            fresh=Client();fresh.force_login(rk);reopen=fresh.get(url)
            check(key+' new session reads exact saved fields and issues',reopen.status_code==200 and reopen.context['current']==meta and reopen.context['history'][0]['before']==sample['review'])
            check(key+' old candidate/detail/history still work',fresh.get('/price-candidates/'+key+'/').status_code==200 and fresh.get('/price-candidates/'+key+'/history/').status_code==200)
            check(key+' stale alternate submission rejected',client.post(url,{**form,'idempotency_key':str(uuid.uuid4())}).status_code==409)
            results.append({'candidate':key,'temporary_save_state':meta['status'],'fields':meta['fields'],'unresolved':meta['unresolved'],'test_revision_id':str(saved.id)})
        # A real pending-price decision can be recorded with an explicit human reason.
        url,form=forms['F2146-BOQ-r12'];last=PriceDraftRevision.objects.filter(candidate_key='F2146-BOQ-r12').latest('revision')
        decision={**form,'expected_revision_id':str(last.id),'idempotency_key':str(uuid.uuid4()),
            'unit_price_raw_value':'142.11','unit_price_raw_state':'confirmed',
            'unit_price_raw_reason':'隔离程序验证：采用现有旧摘录数值；实际业务决议须由真人另行提交。'}
        protected=list(PriceDraftRevision.objects.filter(candidate_key='F2218-BOQ-r9').values_list('id','snapshot_sha256'))
        check('explicit numeric decision saved with before/after and reason',client.post(url,decision).status_code==302)
        saved=PriceDraftRevision.objects.filter(candidate_key='F2146-BOQ-r12').latest('revision')
        check('decision preserves blank spec and source token and NEEDS_REVIEW',saved.snapshot['real_review']['status']=='NEEDS_REVIEW' and saved.snapshot['real_review']['fields']['unit_price_raw']['value']=='142.11' and saved.supersedes.snapshot['real_review']['fields']['unit_price_raw']['value']=='142.11000000000001' and saved.snapshot['real_review']['fields']['specification']['value'] is None)
        check('numeric decision does not change other sample',list(PriceDraftRevision.objects.filter(candidate_key='F2218-BOQ-r9').values_list('id','snapshot_sha256'))==protected)
        check('both samples retain original draft digest',all(checked_snapshot(PriceDraftRevision.objects.get(pk=r['revision_id']))['origin']==r['origin'] for r in prepared))
        check('RK original first-loop history untouched',list(PriceDraftRevision.objects.filter(candidate_key=CANDIDATE).values_list('id','snapshot_sha256'))==first_records)
        check('new approvals and price publications remain zero',PriceRevision.objects.count()==PricePublication.objects.count()==ReviewDecision.objects.count()==0)
        check('unselected candidate still unavailable',client.get('/price-candidates/F2141-BOQ-r15/human-review/').status_code==404)
    connections.close_all()
check('verification did not write production state',capture('registry')==real_before)
check('demo never changed',capture('demo')==demo_before==before['demo'])
check('global roles, permissions and groups unchanged',all(real_before[k]==before['registry'][k] for k in ['profiles','permissions','groups']))
check('all source files still unchanged after verification',all(sha(v['original_path'])==v['original_sha256'] for v in source_before.values()))
check('candidate package files still unchanged',all(sha(ROOT/'runtime/registry/price-candidates'/p)==v for p,v in package_hashes.items()))
report={'scope':'isolated SQLite copy of REAL registry and source files; no production human approval',
    'selected_candidates':list(STEP2_CANDIDATES),'passed':len(checks),'checks':checks,
    'source_cell_values':originals,'temporary_results':results,
    'production_new_state':'two AWAITING_HUMAN_REVIEW tasks only','production_human_submitted_by_agent':False,
    'first_loop_at_start':json.loads((OUT/'first-loop-at-start.json').read_text(encoding='utf-8')),
    'limits':'native XLSX BOQ and DOCX contracts only; human contract applicability and numeric interpretation still pending'}
(OUT/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'passed':len(checks),'selected':list(STEP2_CANDIDATES),'temporary_save_states':[r['temporary_save_state'] for r in results],'production_human_submitted_by_agent':False},ensure_ascii=False))

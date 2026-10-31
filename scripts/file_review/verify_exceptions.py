"""Execute file review using actual packets in a disposable REAL database copy."""
import os, sys, json, copy, hashlib, shutil, sqlite3, tempfile, uuid, time
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from html.parser import HTMLParser
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.db import connections,transaction
from django.contrib.auth import get_user_model
from django.test import Client,override_settings
from django.test.utils import setup_test_environment
from backend.core.models import PriceDraftRevision,AuditEvent
from backend.pricing.file_review import load_file,issues,initial_shared,preview,save_batch,sign,unsign,SHARED,numeric_presentation,bulk_eligible
from backend.pricing.real_loop import save_review
from backend.ingestion.storage import IngestionError
from scripts.authority_service.state import capture

OUT=ROOT/'docs/file-human-review';OUT.mkdir(parents=True,exist_ok=True)
checks=[]
def check(name,ok):
    assert ok,name
    checks.append({'check':name,'passed':True})
def blocked(name,fn):
    try:fn()
    except IngestionError:check(name,True)
    else:check(name,False)
class Hidden(HTMLParser):
    def __init__(self,html):super().__init__();self.values={};self.feed(html)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='input' and a.get('type')=='hidden':self.values[a.get('name')]=a.get('value','')
def clone_payload(file,rk,ids=None,edits=None):
    shared=initial_shared(file)
    contract=next(p for p in file['proof_objects'] if p.locator.get('block')=='word/document.xml#B26')
    for k in ['project_contract','stage']:
        shared[k].update(state='confirmed',evidence_id=str(contract.id),reason='仅隔离真实副本验证共享判断，不代表生产业务确认。')
    return dict(source_id='F2219',token=file['token'],shared=shared,
        selected=ids or [r['id'] for r in file['rows']],edits=edits or {},method='cents',
        reason='仅隔离真实副本验证整表保存；本测试不代表RK完成真实工程判断。',
        unresolved=['单价税口径、供料、日期仍未知；附件数量不是实际完成量。'],background_checked=True)

setup_test_environment(); before={'registry':capture('registry'),'demo':capture('demo')}
production=load_file(get_user_model().objects.get(username='RK'),'F2219')
sample={'source_id':'F2219','filename':production['filename'],'path':production['source'].original_path,
    'worksheet':production['worksheet'],'total':production['total'],'confirmed':production['confirmed'],
    'cents_normal':sum(not issues(r,'cents') for r in production['rows']),
    'exact_normal':sum(not issues(r,'exact') for r in production['rows']),
    'exceptions':[{'id':r['id'],'reasons':issues(r,'cents')} for r in production['rows'] if issues(r,'cents')]}
with tempfile.TemporaryDirectory(prefix='rk-real-file-') as folder:
    temp=Path(folder)
    with closing(sqlite3.connect(settings.DATABASES['default']['NAME'])) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as target:db.backup(target)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    original_name=connections['default'].settings_dict['NAME'];connections.close_all()
    connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    try:
      with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        rk=get_user_model().objects.get(username='RK');parser=get_user_model().objects.get(username='system-t07-private-parser')
        client=Client(enforce_csrf_checks=True);client.force_login(rk);url='/human-review-files/F2219/'
        count=PriceDraftRevision.objects.count();audit_count=AuditEvent.objects.count()
        page=client.get(url);file=page.context['file'];token=client.cookies['cost_registry_csrf'].value
        check('whole actual 26 rows on one page',page.status_code==200 and len(file['rows'])==26)
        check('GET read only',PriceDraftRevision.objects.count()==count and AuditEvent.objects.count()==audit_count)
        check('default is strict exact amount comparison',page.context['normal']==9 and page.context['exceptions']==17)
        cents=client.get(url,{'method':'cents'})
        check('explicit cents comparison gives 21 normal and 5 exceptions',cents.context['normal']==21 and cents.context['exceptions']==5)
        check('15 common specific proofs no neighbouring row evidence',len(file['proof_objects'])==15 and all(p.locator.get('cell_range')=='A3:L3' or p.locator['kind']=='body' for p in file['proof_objects']))
        check('candidate background not silently confirmed',all(v['state']!='confirmed' for v in initial_shared(file).values()))
        check('no normal rows default selected',not any(r['selected'] for r in page.context['file']['rows']))
        check('existing compact review unchanged',client.get('/price-candidates/F2218-BOQ-r9/human-review/').context['current']['status']=='HUMAN_CONFIRMED')
        check('other account cannot load file',Client().get(url).status_code==302)
        wrong=Client();wrong.force_login(parser);check('assigned reviewer restriction reused',wrong.get(url).status_code==409)
        check('unknown file unavailable',client.get('/human-review-files/F9999/').status_code==409)
        check('wrong worksheet unavailable',client.get(url,{'worksheet':'no such sheet'}).status_code==409)
        check('same origin JS asset served',client.get('/assets/file-review.js').status_code==200)
        payload=clone_payload(file,rk);p=preview(rk,**payload)
        check('server excludes real anomalies even tampered all rows selection',len(p['plans'])==21 and len(p['skipped'])==5)
        check('real unknown original row remains null',next(r for r in file['rows'] if r['id'].endswith('r35'))['values']['unit_price_raw'] is None)
        bad=copy.deepcopy(payload);bad['background_checked']=False;blocked('file attribution attestation required',lambda:preview(rk,**bad))
        bad=copy.deepcopy(payload);bad['shared']['project_contract']['state']='unknown';bad['shared']['project_contract'].update(value=None,evidence_id=None)
        blocked('uncertain contract cannot bulk confirm',lambda:preview(rk,**bad))
        bad=copy.deepcopy(payload);bad['shared']['project_contract']['value']='隔离测试不同合同'
        blocked('bulk cannot silently switch contract affiliation',lambda:preview(rk,**bad))
        bad=copy.deepcopy(payload);bad['selected']=['F2218-BOQ-r10'];blocked('cross file selection blocked',lambda:preview(rk,**bad))
        bad=copy.deepcopy(payload);bad['shared']['tax_basis']['value']='含税';blocked('unknown cannot assert inferred tax',lambda:preview(rk,**bad))
        bad=copy.deepcopy(payload);bad['shared']['stage']['evidence_id']=str(file['rows'][0]['entry']['proof'].id)
        blocked('row proof cannot pretend shared proof',lambda:preview(rk,**bad))
        key='F2219-BOQ-r9';bad=clone_payload(file,rk,[key],{key:{'values':{'name':'碳钢通风管道（隔离验证修订）'},'reason':''}})
        blocked('edit requires per row reason',lambda:preview(rk,**bad))
        bad['edits'][key]['reason']='隔离真实副本修订测试，不是生产名称更正。';edited=preview(rk,**bad)
        check('quick correction retains original plus explicit changes',len(edited['plans'])==1 and edited['plans'][0]['before']['name']=='碳钢通风管道' and edited['plans'][0]['changes'])
        with transaction.atomic():
            quick=save_batch(rk,edited,str(uuid.uuid4()),True)
            revised=PriceDraftRevision.objects.get(id=quick.payload['results'][0]['revision_id'])
            check('quick edit actually saves through bulk adapter with before/after and reason',revised.snapshot['real_review']['fields']['name']['value']==edited['plans'][0]['changes']['name'] and revised.supersedes.snapshot['real_review']['fields']['name']['value']=='碳钢通风管道' and revised.snapshot['real_review']['fields']['name']['reason']==bad['edits'][key]['reason'])
            check('quick single deselection batch does not touch neighbours',len(quick.payload['results'])==1 and PriceDraftRevision.objects.count()==count+1)
            transaction.set_rollback(True)
        bad=clone_payload(file,rk,[key],{key:{'values':{'amount_raw':'175.49'},'reason':'隔离验证金额复算'}})
        mismatch=preview(rk,**bad);check('edited amount mismatch left out',not mismatch['plans'] and mismatch['skipped'])
        bad=clone_payload(file,rk,[key],{key:{'values':{'unit_raw':'项'},'reason':'隔离验证单位冲突'}})
        check('unit correction requires detailed row review',not preview(rk,**bad)['plans'])
        post={'action':'preview','context_token':sign(file['token']),'method':'cents','candidate_ids':payload['selected'],
            'edits_json':'{}','reason':payload['reason'],'unresolved':'\n'.join(payload['unresolved']),'background_checked':'yes','csrfmiddlewaretoken':token}
        for k,f in payload['shared'].items():
            for suffix,source in [('value','value'),('state','state'),('proof','evidence_id'),('reason','reason')]:post[k+'_'+suffix]=f[source] or ''
        # Focused exception UI on the same actual source; all writes roll back in the real copy.
        testrow=next(r for r in file['rows'] if r['id']=='F2219-BOQ-r10')
        check('real r10 float tail not a price conflict but specification remains',not any('numeric_token' in i or '精度' in i for i in issues(testrow,'cents')) and 'T04-Q04' in testrow['entry']['packet']['gaps'])
        for k in ['unit_price_raw']:
            check('r10 shows decimal value and preserves original packet',testrow['values'][k]=='140.17' and testrow['entry']['packet']['fields'][4]['source_text']=='140.16999999999999')
        tailpage=client.get('/price-candidates/F2219-BOQ-r10/human-review/')
        tailfield=next(f for f in tailpage.context['fields'] if f['key']=='unit_price_raw')
        check('full review decimal tail informational rather than conflict',tailfield['value']=='140.17' and not tailfield['issues'] and not tailfield['difference'])
        from backend.workbench.file_exception_views import exception_keys
        check('focused keys r8 only specification',exception_keys(file['rows'][0],'cents')==['specification'])
        check('focused keys r17 unit only despite numerical tails',exception_keys(next(r for r in file['rows'] if r['id'].endswith('r17')),'cents')==['unit_raw'])
        check('r35 missing price not auto-filled',set(exception_keys(next(r for r in file['rows'] if r['id'].endswith('r35')),'cents'))=={'specification','unit_price_raw','amount_raw'})
        opened=client.post(url,{**post,'action':'exception:F2219-BOQ-r8'})
        check('focused real r8 opens without confirmation write',opened.status_code==200 and len(opened.context['exceptions'])==1 and PriceDraftRevision.objects.count()==count)
        check('only exception field has a decision select',opened.content.decode().count('_state"')==1)
        check('ordinary values and shared context readable without repeated inputs',len(opened.context['ordinary'])==5 and len(opened.context['shared'])==8)
        rejected=client.post(url,{**post,'action':'exception:F2219-BOQ-r8','background_checked':''})
        check('file background human attestation cannot be bypassed',rejected.status_code==409 and PriceDraftRevision.objects.count()==count)
        check('cross file exception rejected',client.post(url,{**post,'action':'exception:F2218-BOQ-r10'}).status_code==409)
        exfield=opened.context['exceptions'][0];ex_token=Hidden(opened.content.decode()).values['exception_token']
        exurl='/human-review-files/F2219/exception/save/'
        exdata={'exception_token':ex_token,'specification_value':exfield['value'],'specification_state':'confirmed',
            'specification_reason':'仅在真实资料隔离副本测试：确认抄录，不代表工程人员核定参数。',
            'reason':'真实副本保存测试，非RK生产业务确认。','unresolved':'参数的工程适用性未确认；税、供料、时点保持未知。',
            'ordinary_checked':'yes','human_checked':'yes','disposition':'review','csrfmiddlewaretoken':token}
        check('focused CSRF enforced',client.post(exurl,{k:v for k,v in exdata.items() if k!='csrfmiddlewaretoken'}).status_code==403)
        check('ordinary fields human statement required',client.post(exurl,{**exdata,'ordinary_checked':''}).status_code==400 and PriceDraftRevision.objects.count()==count)
        check('final human statement required',client.post(exurl,{**exdata,'human_checked':''}).status_code==400 and PriceDraftRevision.objects.count()==count)
        check('tampered focused signature blocked',client.post(exurl,{**exdata,'exception_token':ex_token+'bad'}).status_code==409 and PriceDraftRevision.objects.count()==count)
        wrong=Client();wrong.force_login(parser)
        check('focused save other actor blocked',wrong.post(exurl,exdata).status_code==409 and PriceDraftRevision.objects.count()==count)
        with transaction.atomic():
            pending=client.post(exurl,{**exdata,'specification_state':'needs_review'})
            check('focused pending saves NEEDS_REVIEW using existing rules',pending.status_code==200 and pending.context['result'].snapshot['real_review']['status']=='NEEDS_REVIEW')
            state=client.get('/human-review-files/F2219/state/').json()
            check('pending stays in exception region on reopen',next(r for r in state['rows'] if r['id'].endswith('r8'))['status']=='NEEDS_REVIEW')
            check('pending does not affect adjacent item',next(r for r in state['rows'] if r['id'].endswith('r9'))['status']=='AWAITING_HUMAN_REVIEW')
            transaction.set_rollback(True)
        with transaction.atomic():
            saved=client.post(exurl,exdata)
            check('only anomaly judgment plus ordinary attestation can save confirmed',saved.status_code==200 and saved.context['result'].snapshot['real_review']['status']=='HUMAN_CONFIRMED')
            record=saved.context['result'];meta=record.snapshot['real_review']
            check('focused save creates independent revision and original audit',PriceDraftRevision.objects.count()==count+1 and AuditEvent.objects.count()==audit_count+1 and AuditEvent.objects.filter(entity_id=record.id,actor=rk,operation='price.real_loop.human_review').exists())
            check('focused unknown context remains null',all(meta['fields'][k]['state']=='unknown' and meta['fields'][k]['value'] is None for k in ['tax_basis','supply_mode','currency','business_date','measurement_basis','zone_candidate']))
            check('original evidence and packet preserved in focused save',record.snapshot['origin']==record.supersedes.snapshot['origin'] and meta['fields']['specification']['locator']==exfield['locator'])
            refreshed=client.get(url,{'method':'cents'})
            r8=next(r for r in refreshed.context['file']['rows'] if r['id'].endswith('r8'))
            check('confirmed item displayed checked disabled no active anomaly',r8['selected'] and not r8['eligible'] and not r8['issues'] and refreshed.context['exceptions']==4)
            state=client.get('/human-review-files/F2219/state/').json()
            check('live main table state endpoint returns new head and confirmed status',next(r for r in state['rows'] if r['id'].endswith('r8'))['status']=='HUMAN_CONFIRMED' and unsign(state['context_token'])['heads']['F2219-BOQ-r8']==str(record.id))
            check('focused stale submit never creates duplicate revision',client.post(exurl,exdata).status_code==409 and PriceDraftRevision.objects.count()==count+1)
            dp=client.get('/price-candidates/F2219-BOQ-r8/human-review/')
            check('focused result available in complete before after history',dp.context['current']['status']=='HUMAN_CONFIRMED' and len(dp.context['history'])==2)
            check('individual evidence still accessible',client.get('/evidence/'+str(file['rows'][0]['entry']['proof'].id)+'/').status_code==200)
            transaction.set_rollback(True)
        check('CSRF cannot be bypassed',client.post(url,{k:v for k,v in post.items() if k!='csrfmiddlewaretoken'}).status_code==403)
        page=client.post(url,post);check('HTTP preview actual 21 saves 5 skips but no writes',page.status_code==200 and len(page.context['draft']['plans'])==21 and PriceDraftRevision.objects.count()==count)
        signed=Hidden(page.content.decode()).values['preview_token']
        commit={'action':'commit','preview_token':signed,'human_checked':'yes','csrfmiddlewaretoken':token}
        check('final human attestation independently required',client.post(url,{**commit,'human_checked':''}).status_code==409 and PriceDraftRevision.objects.count()==count)
        check('invalid signature never writes',client.post(url,{**commit,'preview_token':signed+'bad'}).status_code==409 and PriceDraftRevision.objects.count()==count)
        # Fail after one real row succeeds; outer transaction must roll back both revisions/audits.
        calls=[]
        def interrupted(*args,**kwargs):
            calls.append(1)
            if len(calls)==2:raise IngestionError('real_loop_busy')
            return save_review(*args,**kwargs)
        with patch('backend.pricing.file_review.save_review',interrupted):
            failed=client.post(url,commit)
        check('individual failure visible with candidate and all batch rolled back',failed.status_code==409 and 'F2219-BOQ-r11' in failed.content.decode() and PriceDraftRevision.objects.count()==count and AuditEvent.objects.count()==audit_count)
        started=time.perf_counter();result=client.post(url,commit);elapsed=time.perf_counter()-started
        check('real copy bulk commit works',result.status_code==302)
        receipt=AuditEvent.objects.get(operation='price.file_review.confirm');results=receipt.payload['results']
        check('21 independent revisions and row audits plus one shared receipt',len(results)==21 and PriceDraftRevision.objects.count()==count+21 and AuditEvent.objects.count()==audit_count+22)
        from backend.pricing.history_query import confirmed_records
        check('batch confirmation enters existing confirmed-only history query',{r['candidate_id'] for r in confirmed_records(rk)}=={'F2218-BOQ-r9',*[r['id'] for r in results]})
        saved_ids={r['id'] for r in results};exceptions={r['id'] for r in p['skipped']}
        check('5 exceptions never saved',all(PriceDraftRevision.objects.filter(candidate_key=k).count()==1 for k in exceptions))
        check('shared receipt keeps skips and actor time',len(receipt.payload['skipped'])==5 and receipt.actor==rk and receipt.created_at and receipt.payload['shared']==payload['shared'])
        for item in results:
            d=PriceDraftRevision.objects.get(id=item['revision_id']);m=d.snapshot['real_review'];orig=d.snapshot['origin']
            check(item['id']+' separate status actor time origin and audit',m['status']=='HUMAN_CONFIRMED' and d.actor==rk and d.created_at and d.supersedes_id and AuditEvent.objects.filter(operation='price.real_loop.human_review',entity_id=d.id,actor=rk).exists() and orig==d.supersedes.snapshot['origin'])
            check(item['id']+' native evidence and raw token unchanged',all(m['fields'][f['key']]['value']==numeric_presentation(orig).get(f['key'],{}).get('value',f['source_text']) and m['fields'][f['key']]['evidence_id']==f['evidence_id'] and m['fields'][f['key']]['locator']==f['locator'] for f in orig['fields']))
            check(item['id']+' unknown stays null',all(m['fields'][k]['value'] is None and m['fields'][k]['state']=='unknown' and m['fields'][k]['evidence_id'] is None for k in ['tax_basis','supply_mode','currency','business_date','measurement_basis','zone_candidate']))
        check('retry same commit idempotent',client.post(url,commit).status_code==302 and PriceDraftRevision.objects.count()==count+21 and AuditEvent.objects.count()==audit_count+22)
        other=Client();other.force_login(rk);reopened=other.get(result.url)
        check('new session reopen shows per row state and summary',reopened.context['file']['confirmed']==21 and reopened.context['receipt'].id==receipt.id)
        original=next(r for r in file['rows'] if r['id']==key)
        dpage=other.get('/price-candidates/'+key+'/human-review/')
        check('row detailed history before after still correct',dpage.context['current']['status']=='HUMAN_CONFIRMED' and len(dpage.context['history'])==2)
        for row in file['rows']:
            evidence=other.get('/evidence/'+str(row['entry']['proof'].id)+'/')
            check(row['id']+' original row evidence accessible',evidence.status_code==200)
        download=other.get('/evidence/'+str(file['rows'][0]['entry']['proof'].id)+'/download/')
        raw=b''.join(download.streaming_content);check('real original Excel download exact source digest',hashlib.sha256(raw).hexdigest()==file['rows'][0]['entry']['packet']['source_sha256']);download.close()
        check('stale earlier preview blocked',client.post(url,{**post}).status_code==409 and PriceDraftRevision.objects.count()==count+21)
        # Real row correction save exercise on same selected file, never touching a second source.
        fresh=load_file(rk,'F2219');special=next(r for r in fresh['rows'] if r['id']==key)
        current=PriceDraftRevision.objects.get(id=results[0]['revision_id']);meta=current.snapshot['real_review']
        fields=copy.deepcopy(meta['fields']);fields['name'].update(value='碳钢通风管道（隔离验证更正）',reason='仅隔离副本人工更正保存测试。')
        corrected=save_review(rk,key,{'base_sha256':special['packet_sha256'],'expected_revision_id':str(current.id),'idempotency_key':str(uuid.uuid4()),'fields':fields,'unresolved':meta['unresolved'],'reason':'隔离修订，验证过期批次不能重放。','human_checked':True})
        check('later row change blocks old batch receipt replay',client.post(url,commit).status_code==409)
        check('other source revision counts unaffected in actual test copy',PriceDraftRevision.objects.exclude(candidate_key__startswith='F2219-').count()==count-26)
    finally:
        connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('production business data and demo untouched',capture('registry')==before['registry'] and capture('demo')==before['demo'])
baseline=json.loads((OUT/'baseline.json').read_text(encoding='utf-8'))
check('existing saved states/models/migrations unchanged',all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==sha for p,sha in baseline['protected'].items() if p!='backend/workbench/real_review_views.py'))
check('original business sources unchanged',all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==sha for p,sha in baseline['originals'].items()))
check('controlled sources unchanged',all(hashlib.sha256((ROOT/'runtime/registry/evidence'/p).read_bytes()).hexdigest()==sha for p,sha in baseline['controlled'].items()))
report={'passed':len(checks),'sample':sample,'checks':checks,'production_human_writes':0,
    'bulk_save_21_seconds':round(elapsed,2),
    'scope':'actual real registry copied to disposable directory; test identity is not business approval'}
(OUT/'exception-update/verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'sample':sample,'production_human_writes':0},ensure_ascii=False,indent=2))

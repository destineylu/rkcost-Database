"""Verify feedback and existing saves in a disposable copy of the actual registry."""
import os,sys,json,copy,sqlite3,shutil,tempfile,hashlib
from pathlib import Path
from contextlib import closing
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
from backend.pricing.file_review import load_file,initial_shared,sign,issues,bulk_eligible,reviewed_source_gaps
from backend.pricing.real_loop import CORE_FIELDS
from scripts.authority_service.state import capture
checks=[]
def check(name,ok):
    assert ok,name
    checks.append(name);print('PASS: '+name,flush=True)
class Hidden(HTMLParser):
    def __init__(self,html):super().__init__();self.values={};self.feed(html)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='input' and a.get('type')=='hidden':self.values[a.get('name')]=a.get('value','')
def form(page):
    post=Hidden(page.content.decode()).values
    for f in page.context['fields']:
        if f['optional']:continue
        post.update({f['key']+'_value':f['value'] or '',f['key']+'_state':'unknown' if f['empty_original'] else 'confirmed',
            f['key']+'_proof':f['evidence_id'] or '',f['key']+'_reason':f['reason']})
    post.update(reason='仅隔离真实资料副本验证反馈和保存，不代表RK的业务确认。',human_checked='yes',unresolved='税、供材、计量和日期仍未知。',disposition='review')
    return post
setup_test_environment()
before={'registry':capture('registry'),'demo':capture('demo')}
protected=[ROOT/'backend/pricing/real_loop.py',ROOT/'backend/core/models.py',*list((ROOT/'backend/core/migrations').glob('*.py'))]
hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in protected}
with tempfile.TemporaryDirectory(prefix='real-blocker-feedback-') as folder:
    temp=Path(folder)
    with closing(sqlite3.connect(settings.DATABASES['default']['NAME'])) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as dest:db.backup(dest)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    original_name=connections['default'].settings_dict['NAME'];connections.close_all()
    connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    try:
      with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver']):
        rk=get_user_model().objects.get(username='RK');client=Client(enforce_csrf_checks=True);client.force_login(rk)
        url='/price-candidates/F2219-BOQ-r8/human-review/';page=client.get(url)
        check('F2219 real row accessible and top field anchors rendered',page.status_code==200 and 'id="review-blockers"' in page.content.decode() and 'id="field-unit_price_raw"' in page.content.decode())
        check('optional background has no decisions or consent controls',all('name="'+k+'_state"' not in page.content.decode() for k in ['currency','tax_basis','supply_mode','measurement_basis','business_date','zone_candidate']) and 'keep_unproven_background' not in page.content.decode())
        csrf=client.cookies['cost_registry_csrf'].value;post=form(page);post['csrfmiddlewaretoken']=csrf
        original_optional={k:copy.deepcopy(v) for k,v in page.context['current']['fields'].items() if k not in CORE_FIELDS}
        with transaction.atomic():
          count=PriceDraftRevision.objects.count();audit=AuditEvent.objects.count()
          # Obsolete optional inputs must not silently turn unknown background into facts.
          submitted={**post,'tax_basis_state':'confirmed','tax_basis_value':'测试旧表单输入，不得保存'}
          saved=client.post(url,submitted)
          check('A: actual known price saves via existing service',saved.status_code==302)
          reopened=client.get(url);meta=reopened.context['current']
          check('A: HUMAN_CONFIRMED with zero core blockers',meta['status']=='HUMAN_CONFIRMED' and not reopened.context['blockers'])
          check('A: optional unknowns remain unknown and unchanged',all(meta['fields'][k]==v for k,v in original_optional.items() if k!='currency') and all(meta['fields'][k]['value'] is None for k in ['tax_basis','supply_mode','measurement_basis','business_date']))
          check('A: independent revision audit and original packet retained',PriceDraftRevision.objects.count()==count+1 and AuditEvent.objects.count()==audit+1 and reopened.context['history'][0]['revision'].snapshot['origin']==page.context['candidate'])
          check('A: persisted known values and evidence reopen consistently',meta['fields']['unit_price_raw']['value']=='429.74' and meta['fields']['amount_raw']['value']=='2578.44' and client.get('/evidence/'+meta['fields']['unit_price_raw']['evidence_id']+'/').status_code==200)
          transaction.set_rollback(True)
        with transaction.atomic():
          count=PriceDraftRevision.objects.count();audit=AuditEvent.objects.count()
          bad=client.post(url,{**post,'unit_price_raw_proof':''})
          b=bad.context['blockers']
          check('B: missing price proof rejects save and names the exact field',bad.status_code==400 and any(v['key']=='unit_price_raw' and '依据' in v['reason'] for v in b) and '保存未完成' in bad.content.decode())
          check('B: rejected save makes no revision or audit',PriceDraftRevision.objects.count()==count and AuditEvent.objects.count()==audit)
          check('B: focus metadata and link target available',bad.context['feedback']['failed'] and '#field-unit_price_raw' in bad.content.decode())
          corrected=client.post(url,{**post,'unit_price_raw_value':'429.75','unit_price_raw_reason':''})
          check('B: changed value without reason is specifically explained',corrected.status_code==400 and any(v['key']=='unit_price_raw' and '更正理由' in v['reason'] for v in corrected.context['blockers']))
          pending=client.post(url,{**post,'unit_price_raw_state':'needs_review'})
          check('B: truthful incomplete judgment saves NEEDS_REVIEW instead of false confirmation',pending.status_code==302 and client.get(url).context['current']['status']=='NEEDS_REVIEW' and any(b['key']=='unit_price_raw' for b in client.get(url).context['blockers']))
          transaction.set_rollback(True)
        missingurl='/price-candidates/F2219-BOQ-r35/human-review/';missing=client.get(missingurl);missingpost=form(missing);missingpost['csrfmiddlewaretoken']=csrf
        check('C: real scaffold source has no price and fields stay unknown',missing.context['candidate']['id']=='F2219-BOQ-r35' and all(next(f for f in missing.context['fields'] if f['key']==k)['empty_original'] for k in ['specification','unit_price_raw','amount_raw']))
        with transaction.atomic():
          result=client.post(missingurl,missingpost);reopened=client.get(missingurl)
          check('C: original missing facts can save NEEDS_REVIEW without invented values',result.status_code==302 and reopened.context['current']['status']=='NEEDS_REVIEW' and all(reopened.context['current']['fields'][k]['value'] is None for k in ['specification','unit_price_raw','amount_raw']))
          check('C: blockers contain only the three missing core fields',{b['key'] for b in reopened.context['blockers']}=={'specification','unit_price_raw','amount_raw'})
          check('C: successful missing-source save is not described as failed', '保存成功：人工核对已完成' in reopened.content.decode() and '保存未完成' not in reopened.content.decode())
          check('C: source gaps are limitations rather than actionable tasks',not reopened.context['actionable'] and {f['key'] for f in reopened.context['limitations']}=={'specification','unit_price_raw','amount_raw'} and '原资料缺项 · 无需操作' in reopened.content.decode())
          summary=reopened.content.decode().split('id="review-blockers"',1)[1].split('</section>',1)[0]
          check('C: saved NEEDS has no gap handling links or repeated declaration prompt',reopened.context['saved_review'] and '去处理' not in summary and 'id="save-prerequisites" hidden' in summary and '已保存，继续下一条' in summary)
          next_id=reopened.context['batch_navigation']['next'];revision_count=PriceDraftRevision.objects.count();audit_count=AuditEvent.objects.count()
          continued=client.get('/price-candidates/'+next_id+'/human-review/')
          check('C: direct continue does not require re-saving or write business data',continued.status_code==200 and PriceDraftRevision.objects.count()==revision_count and AuditEvent.objects.count()==audit_count)
          transaction.set_rollback(True)
        with transaction.atomic():
          fresh=client.get(missingurl);nextpost=form(fresh);nextpost.update(csrfmiddlewaretoken=csrf,save_next='yes')
          nextresult=client.post(missingurl,nextpost)
          check('C: save-and-next succeeds despite original missing values',nextresult.status_code==302 and nextresult.url=='/price-candidates/'+fresh.context['batch_navigation']['next']+'/human-review/' and client.get(missingurl).context['current']['status']=='NEEDS_REVIEW')
          transaction.set_rollback(True)
        with transaction.atomic():
          oldpost={**missingpost,'unit_price_raw_state':'confirmed','amount_raw_state':'confirmed','specification_state':'confirmed'}
          check('old empty confirmed choices safely retain unknown rather than inventing facts',client.post(missingurl,oldpost).status_code==302 and client.get(missingurl).context['current']['status']=='NEEDS_REVIEW')
          transaction.set_rollback(True)
        file=load_file(rk,'F2219');fp=client.get('/human-review-files/F2219/',{'method':'cents'});html=fp.content.decode()
        linked={r['key']:r for r in fp.context['shared'] if r['key'] in ['project_contract','stage']}
        check('file background displays actual contract title and local Excel header instead of evidence-number selectors',
          all(r['linked'] for r in linked.values()) and '工程名称' in linked['project_contract']['proof'].raw_text
          and linked['stage']['proof'].occurrence_id==file['source'].id
          and all('select name="'+k+'_proof"' not in html and 'select name="'+k+'_state"' not in html for k in linked)
          and '合同清单附件中的原始价格' in html and '证据位置由程序关联' in html)
        check('automatic evidence association is preparation rather than human confirmation',
          all(r['state']=='needs_review' for r in linked.values()))
        compact=Hidden(html).values
        for f in fp.context['shared']:
          if f['key'] in linked:continue
          for suffix in ['value','state','reason']:compact[f['key']+'_'+suffix]=f[suffix] or ''
          compact[f['key']+'_proof']=f['evidence_id'] or ''
        compact.update(action='preview',method='cents',candidate_ids=[r['id'] for r in file['rows'] if bulk_eligible(r,'cents')],
          reason='仅隔离真实副本验证整体背景核对，无需手选证据；非生产判断。',unresolved='',csrfmiddlewaretoken=csrf)
        count=PriceDraftRevision.objects.count();audit=AuditEvent.objects.count()
        refused=client.post('/human-review-files/F2219/',compact)
        check('readonly linked background still requires one human background attestation',
          refused.status_code==409 and PriceDraftRevision.objects.count()==count and AuditEvent.objects.count()==audit)
        changed=client.post('/human-review-files/F2219/',{**compact,'background_checked':'yes',
          'project_contract_proof':linked['stage']['evidence_id']})
        check('tampered evidence association is refused without business writes',
          changed.status_code==409 and '关联已变化' in changed.content.decode() and PriceDraftRevision.objects.count()==count)
        auto_preview=client.post('/human-review-files/F2219/',{**compact,'background_checked':'yes'})
        check('one background attestation previews normal prices with no per-field choices or manual reasons',
          auto_preview.status_code==200 and len(auto_preview.context['draft']['plans'])==len(compact['candidate_ids'])
          and all(auto_preview.context['draft']['shared'][k]['state']=='confirmed' for k in linked)
          and PriceDraftRevision.objects.count()==count and AuditEvent.objects.count()==audit)
        check('shared optional unknowns retain no inferred values or evidence',
          all(auto_preview.context['draft']['shared'][k]['state']=='unknown'
              and auto_preview.context['draft']['shared'][k]['value'] is None
              and auto_preview.context['draft']['shared'][k]['evidence_id'] is None
              for k in ['tax_basis','supply_mode','business_date','measurement_basis']))
        check('file page explains issues or completed source gaps without internal numeric flags',('项待处理' in html or '人工核对已完成 · 原表缺项' in html) and 'unit_price_unknown' not in html and 'scale_exceeds_10' not in html)
        check('file diagnostic translation does not change eligible rows',all(bool(r['issues'])==bool(issues(r,'cents')) for r in fp.context['file']['rows']))
        with transaction.atomic():
          updated=client.post(missingurl,missingpost);fp=client.get('/human-review-files/F2219/',{'method':'cents'})
          gap=next(r for r in fp.context['file']['rows'] if r['id']=='F2219-BOQ-r35')
          check('completed gap row displays a readonly processed check without price eligibility',updated.status_code==302 and gap['gap_reviewed'] and gap['selected'] and not gap['eligible'] and gap['status']=='NEEDS_REVIEW')
          check('completed gap no longer counts as an actionable exception',fp.context['gap_reviewed_count']>=1 and fp.context['exceptions']==sum(bool(issues(r,'cents')) and not r['gap_reviewed'] for r in fp.context['file']['rows']))
          live=client.get('/human-review-files/F2219/state/').json()
          check('live refresh carries processed gap without changing underlying status',next(r for r in live['rows'] if r['id']=='F2219-BOQ-r35')['gap_reviewed'] and next(r for r in live['rows'] if r['id']=='F2219-BOQ-r35')['status']=='NEEDS_REVIEW')
          # Reject a merely saved but incompletely checked known-price row as completed-gap UI.
          assert not reviewed_source_gaps(page.context['candidate'],{**page.context['current'],'status':'NEEDS_REVIEW'})
          check('ordinary NEEDS_REVIEW records are never treated as completed missing-source rows',True)
          actual=load_file(rk,'F2219');selected=[r['id'] for r in actual['rows'] if bulk_eligible(r,'cents')]
          check('real file has normal candidate prices for the full workflow',len(selected)>0)
          bulkshared=initial_shared(actual)
          contract=next(p for p in actual['proof_objects'] if p.locator.get('block')=='word/document.xml#B26')
          for k in ['project_contract','stage']:bulkshared[k].update(state='confirmed',evidence_id=str(contract.id),reason='仅隔离真实副本验证批量确认，非RK的生产业务判断。')
          bulkpost={**compact,'background_checked':'yes','action':'preview','context_token':sign(actual['token']),'method':'cents','candidate_ids':selected,'edits_json':'{}',
            'reason':'仅隔离真实资料副本验证整张清单预览与保存；不代替RK确认业务事实。','background_checked':'yes','unresolved':'税、供料、业务日期未知。','csrfmiddlewaretoken':csrf}
          count=PriceDraftRevision.objects.count();audit=AuditEvent.objects.count()
          previewpage=client.post('/human-review-files/F2219/',bulkpost)
          check('bulk preview shows final save form with exact selected count and performs no writes',previewpage.status_code==200 and len(previewpage.context['draft']['plans'])==len(selected) and PriceDraftRevision.objects.count()==count and AuditEvent.objects.count()==audit and 'id="file-commit-form"' in previewpage.content.decode())
          check('missing-source processed row cannot enter bulk confirmation plans','F2219-BOQ-r35' not in [r['id'] for r in previewpage.context['draft']['plans']])
          commit={'action':'commit','preview_token':previewpage.context['preview_token'],'csrfmiddlewaretoken':csrf}
          refused=client.post('/human-review-files/F2219/',commit)
          check('final save without personal attestation is refused with no writes',refused.status_code==409 and PriceDraftRevision.objects.count()==count and AuditEvent.objects.count()==audit)
          commit['human_checked']='yes';saved=client.post('/human-review-files/F2219/',commit)
          check('final save succeeds via existing bulk service and returns receipt',saved.status_code==302 and 'receipt=' in saved.url)
          receiptpage=client.get(saved.url);receipt=receiptpage.context['receipt']
          check('every selected price has independent revision and audit',len(receipt.payload['results'])==len(selected) and PriceDraftRevision.objects.count()==count+len(selected) and AuditEvent.objects.count()==audit+len(selected)+1)
          check('saved batch preserves actual automatically linked contract and header proof ids',
            all(client.get('/price-candidates/'+id+'/human-review/').context['current']['fields'][k]['evidence_id']==linked[k]['evidence_id'] for id in selected for k in linked))
          check('reopen shows selected prices confirmed and missing-source row still unknown',all(next(r for r in receiptpage.context['file']['rows'] if r['id']==id)['status']=='HUMAN_CONFIRMED' for id in selected) and client.get(missingurl).context['current']['fields']['unit_price_raw']['value'] is None)
          retry=client.post('/human-review-files/F2219/',commit)
          check('repeated final submission does not duplicate business revisions',retry.status_code==302 and PriceDraftRevision.objects.count()==count+len(selected) and AuditEvent.objects.count()==audit+len(selected)+1)
          transaction.set_rollback(True)
        check('file action bar present independently of table length','workflow-actionbar' in html and 'data-selected-count' in html and '预览所选价格，进入最终确认' in html)
        shared=initial_shared(file)
        contract=next(p for p in file['proof_objects'] if p.locator.get('block')=='word/document.xml#B26')
        for k in ['project_contract','stage']:shared[k].update(state='confirmed',evidence_id=str(contract.id),reason='仅隔离副本验证，非业务判断。')
        filepost={'context_token':sign(file['token']),'method':'cents','action':'exception:F2219-BOQ-r35','edits_json':'{}','background_checked':'yes','csrfmiddlewaretoken':csrf}
        for k,v in shared.items():
          for suffix in ['value','state','reason']:filepost[k+'_'+suffix]=v[suffix] or ''
          filepost[k+'_proof']=v['evidence_id'] or ''
        exception=client.post('/human-review-files/F2219/',filepost)
        check('focused exception page also displays live blocker feedback',exception.status_code==200 and exception.context['feedback']['fields'] and 'review-feedback-data' in exception.content.decode())
        ex=Hidden(exception.content.decode()).values
        for f in exception.context['exceptions']:
          ex[f['key']+'_value']=f['value'] or '';ex[f['key']+'_state']='unknown' if f['empty_original'] else 'confirmed';ex[f['key']+'_reason']=f['reason']
        ex.update(reason='仅隔离副本验证异常资料不足的保存，不代表真人确认。',human_checked='yes',ordinary_checked='yes',disposition='review',unresolved='',csrfmiddlewaretoken=csrf)
        with transaction.atomic():
          saved=client.post('/human-review-files/F2219/exception/save/',ex)
          check('focused exception missing-price result saves with original row service',saved.status_code==200 and client.get(missingurl).context['current']['status']=='NEEDS_REVIEW')
          transaction.set_rollback(True)
        asset=b''.join(client.get('/assets/human-review.js').streaming_content).decode()
        check('same-origin live feedback asset served and no automatic save present','function update()' in asset and 'fetch(' not in asset and 'form.submit' not in asset)
        check('single click has visible validation and submission feedback','本次未保存' in asset and '此条已经保存' in asset and 'form.noValidate=true' in asset and '正在提交核对结果' in asset)
        check('CSRF still rejects untrusted saves',client.post(url,{k:v for k,v in post.items() if k!='csrfmiddlewaretoken'}).status_code==403)
    finally:
      connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('production registry and demo business rows unchanged',before=={'registry':capture('registry'),'demo':capture('demo')})
check('price save service models migrations unchanged',hashes=={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in protected})
baseline=json.loads((ROOT/'docs/file-human-review/baseline.json').read_text(encoding='utf-8'))
for group in ['originals','controlled']:
    def source_path(p):return settings.WORKBENCH_ROOT/'evidence'/p if group=='controlled' else Path(p)
    check(group+' source fingerprints unchanged',all(source_path(p).is_file() and hashlib.sha256(source_path(p).read_bytes()).hexdigest()==sha for p,sha in baseline[group].items()))
out=ROOT/'docs/file-human-review/blocker-feedback';out.mkdir(parents=True,exist_ok=True)
(out/'verification.json').write_text(json.dumps({'scope':'Disposable real registry copy; no production business confirmations','records':['F2219-BOQ-r8','F2219-BOQ-r35'],'checks':checks},ensure_ascii=False,indent=2),encoding='utf-8')
print(str(len(checks))+' checks passed',flush=True)

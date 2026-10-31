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
    checks.append({'check':name,'passed':True});print('PASS: '+name,flush=True)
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

setup_test_environment();before={'registry':capture('registry'),'demo':capture('demo')}
with tempfile.TemporaryDirectory(prefix='rk-real-background-') as folder:
    temp=Path(folder)
    with closing(sqlite3.connect(settings.DATABASES['default']['NAME'])) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as target:db.backup(target)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    original_name=connections['default'].settings_dict['NAME'];connections.close_all()
    connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    try:
      with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        rk=get_user_model().objects.get(username='RK');file=load_file(rk,'F2219');client=Client(enforce_csrf_checks=True);client.force_login(rk)
        url='/price-candidates/F2219-BOQ-r8/human-review/'
        page=client.get(url);csrf=client.cookies['cost_registry_csrf'].value
        check('real full page 10 core fields with nonblocking optional group',page.status_code==200 and sum(not f['optional'] for f in page.context['fields'])==10 and 'optional-background' in page.content.decode())
        check('RMB business default display without false confirmed evidence','人民币（CNY）' in page.content.decode() and '业务默认，非原文确认' in page.content.decode())
        contract=next(p for p in file['proof_objects'] if p.locator.get('block')=='word/document.xml#B26')
        post=Hidden(page.content.decode()).values
        for f in page.context['fields']:
            state='confirmed' if not f['optional'] else 'unknown'
            post.update({f['key']+'_value':f['value'] or '',f['key']+'_state':state,
                f['key']+'_proof':(f['evidence_id'] or '') if state=='confirmed' else '',f['key']+'_reason':f['reason']})
        for k in ['project_contract','stage']:post[k+'_proof']=str(contract.id);post[k+'_reason']='仅真实副本验证，非生产工程判断。'
        post.update(measurement_basis_value='现场实测',measurement_basis_state='confirmed',measurement_basis_proof='',
            reason='仅复现截图保存路径，不代表RK完成工程判断。',human_checked='yes',unresolved='税、供材、计量和日期未知。',csrfmiddlewaretoken=csrf)
        count=PriceDraftRevision.objects.count();audits=AuditEvent.objects.count()
        rejected=client.post(url,post)
        check('unproven optional measurement named without new writes',rejected.status_code==400 and '计量口径选择了已核对' in rejected.content.decode() and PriceDraftRevision.objects.count()==count)
        bad={**post,'keep_unproven_background':'yes','unit_price_raw_proof':''}
        rejected=client.post(url,bad)
        check('optional consent never bypasses missing core price evidence',rejected.status_code==400 and '单价选择了已核对' in rejected.content.decode() and PriceDraftRevision.objects.count()==count)
        check('CSRF still required',client.post(url,{k:v for k,v in post.items() if k!='csrfmiddlewaretoken'}).status_code==403)
        with transaction.atomic():
            saved=client.post(url,{**post,'keep_unproven_background':'yes'})
            check('explicit preserve unknown consent saves real row with existing rules',saved.status_code==302)
            reopened=client.get(url);meta=reopened.context['current']
            check('unknown optional conditions do not block HUMAN_CONFIRMED',meta['status']=='HUMAN_CONFIRMED' and all(meta['fields'][k]['state']=='unknown' for k in ['currency','tax_basis','supply_mode','measurement_basis','business_date']))
            check('measurement not falsely confirmed and input retained in audit',meta['fields']['measurement_basis']['value'] is None and '现场实测' in meta['fields']['measurement_basis']['reason'])
            check('default currency is traceable business rule not fake source value',meta['fields']['currency']['value'] is None and meta['fields']['currency']['evidence_id'] is None and '默认人民币' in meta['fields']['currency']['reason'])
            check('one independent audit revision and evidence chain intact',PriceDraftRevision.objects.count()==count+1 and AuditEvent.objects.count()==audits+1 and reopened.context['history'][0]['revision'].snapshot['origin']==page.context['candidate'])
            fp=client.get('/human-review-files/F2219/',{'method':'cents'});row=next(r for r in fp.context['file']['rows'] if r['id'].endswith('r8'))
            check('confirmed real row returns checked with no anomaly lock',row['selected'] and not row['issues'] and not row['eligible'])
            live=client.get('/human-review-files/F2219/state/').json()
            check('live state returns same confirmation',next(r for r in live['rows'] if r['id'].endswith('r8'))['status']=='HUMAN_CONFIRMED')
            check('other real row not modified',next(r for r in fp.context['file']['rows'] if r['id'].endswith('r9'))['status']=='AWAITING_HUMAN_REVIEW')
            transaction.set_rollback(True)
        with transaction.atomic():
            pending={**post,'keep_unproven_background':'yes','project_contract_state':'needs_review','stage_state':'needs_review'}
            result=client.post(url,pending)
            check('price facts alone retain NEEDS_REVIEW until attribution checked',result.status_code==302 and client.get(url).context['current']['status']=='NEEDS_REVIEW')
            fresh=load_file(rk,'F2219');row=next(r for r in fresh['rows'] if r['id'].endswith('r8'))
            check('human resolved original specification mark no longer blocks selecting row',not issues(row,'cents') and bulk_eligible(row,'cents'))
            fp=client.get('/human-review-files/F2219/',{'method':'cents'})
            check('main table server and JS permit resolved pending row',next(r for r in fp.context['file']['rows'] if r['id'].endswith('r8'))['eligible'] and "['AWAITING_HUMAN_REVIEW','NEEDS_REVIEW']" in b''.join(client.get('/assets/file-review.js').streaming_content).decode())
            from backend.workbench.file_exception_views import exception_keys
            check('resolved specification not repeatedly requested',not exception_keys(row,'cents'))
            args=clone_payload(fresh,rk,['F2219-BOQ-r8']);draft=preview(rk,**args)
            check('existing file preview can complete remaining shared attribution',len(draft['plans'])==1 and not draft['skipped'])
            receipt=save_batch(rk,draft,str(uuid.uuid4()),True)
            check('existing bulk save actually confirms same real row',receipt.payload['results'][0]['status']=='HUMAN_CONFIRMED')
            missing=next(r for r in fresh['rows'] if r['id'].endswith('r35'))
            check('real missing price remains blocked even optional background nonblocking',issues(missing,'cents') and not bulk_eligible(missing,'cents') and missing['values']['unit_price_raw'] is None)
            transaction.set_rollback(True)
        ep=client.get('/evidence/'+str(file['rows'][0]['entry']['proof'].id)+'/')
        check('original real evidence accessible',ep.status_code==200)
    finally:
        connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('production and demo untouched',capture('registry')==before['registry'] and capture('demo')==before['demo'])
baseline=json.loads((OUT/'background-update/baseline.json').read_text(encoding='utf-8'))
check('core save logic models migrations unchanged',all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==v for p,v in baseline['protected'].items()))
old=json.loads((OUT/'baseline.json').read_text(encoding='utf-8'))
check('original and controlled business source files unchanged',all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==v for p,v in old['originals'].items()) and all(hashlib.sha256((ROOT/'runtime/registry/evidence'/p).read_bytes()).hexdigest()==v for p,v in old['controlled'].items()))
(OUT/'background-update/verification.json').write_text(json.dumps({'passed':len(checks),'checks':checks,'production_human_writes':0},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_human_writes':0}))

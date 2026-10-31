"""Focused batch validation in a disposable copy of the REAL registry only."""
import os, sys, json, copy, hashlib, shutil, sqlite3, tempfile, uuid
from pathlib import Path
from contextlib import closing
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.db import connections
from django.contrib.auth import get_user_model
from django.test import Client,override_settings
from django.test.utils import setup_test_environment
from backend.core.models import PriceDraftRevision,AuditEvent
from backend.pricing.review_batch import manifest,progress,prepare_candidate,quality_report
from backend.pricing.real_loop import save_review,REVIEW_FIELDS
from backend.ingestion.storage import IngestionError
from scripts.authority_service.state import capture
from html.parser import HTMLParser

class Forms(HTMLParser):
    def __init__(self,html):
        super().__init__();self.forms=[];self.current=None;self.control=None;self.feed(html)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='form':self.current={};self.forms.append(self.current)
        if self.current is None:return
        if tag=='input' and a.get('name') and a.get('type') not in ['checkbox','submit']:self.current[a['name']]=a.get('value','')
        if tag in ['textarea','select'] and a.get('name'):self.control={'tag':tag,'name':a['name'],'value':'','first':None,'selected':False}
        if tag=='option' and self.control:
            if self.control['first'] is None:self.control['first']=a.get('value','')
            if 'selected' in a:self.control['value']=a.get('value','');self.control['selected']=True
    def handle_data(self,t):
        if self.control and self.control['tag']=='textarea':self.control['value']+=t
    def handle_endtag(self,tag):
        if tag in ['textarea','select'] and self.control:
            c=self.control;self.current[c['name']]=c['value'] if tag=='textarea' or c['selected'] else c['first'];self.control=None
        if tag=='form':self.current=None
    def review(self):return next(f for f in self.forms if 'base_sha256' in f)

OUT=ROOT/'docs/price-review-step-3-5';checks=[]
baseline={'registry':capture('registry'),'demo':capture('demo')}
def check(name,ok):
    assert ok,name
    checks.append({'check':name,'passed':True})
def blocked(name,fn):
    try:fn()
    except IngestionError:check(name,True)
    else:check(name,False)
def url(key):return '/price-candidates/'+key+'/human-review/'
setup_test_environment()
with tempfile.TemporaryDirectory(prefix='rk-real-batch-') as folder:
    temp=Path(folder)
    with closing(sqlite3.connect(settings.DATABASES['default']['NAME'])) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as target:db.backup(target)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    original_name=connections['default'].settings_dict['NAME'];connections.close_all()
    connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    try:
      with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        rk=get_user_model().objects.get(username='RK');parser=get_user_model().objects.get(username='system-t07-private-parser')
        client=Client(enforce_csrf_checks=True);client.force_login(rk)
        batch=progress(rk);check('exact frozen 345 no added IDs',len(batch['rows'])==345 and manifest()['initial_counts']=={'NOT_PREPARED':342,'HUMAN_CONFIRMED':1,'AWAITING_HUMAN_REVIEW':1,'NEEDS_REVIEW':1})
        check('current completion does not claim all reviewed',not batch['complete'] and batch['done']==2)
        check('three contract packages 67 43 235',sorted(p['total'] for p in batch['packages'])==[43,67,235])
        check('first source prioritizes actual restoration',batch['rows'][0]['scope_candidate']=='506')
        index=client.get('/human-review-batch/');check('batch actual HTTP works',index.status_code==200 and '345' in index.content.decode())
        filtered=client.get('/human-review-batch/',{'group':'墙面'});check('professional filter actual rows',all(r['group']=='墙面' for r in filtered.context['page']))
        for key in ['F2218-BOQ-r9','F2141-BOQ-r9','F2146-BOQ-r12']:
            page=client.get(url(key));check(key+' existing human page works',page.status_code==200)
            for pid in [page.context['candidate']['source_evidence_id']]:check(key+' evidence still accessible',client.get('/evidence/'+pid+'/').status_code==200)
        key='F2221-BOQ-r8';page=client.get(url(key));n=PriceDraftRevision.objects.count()
        check('GET unprepared is read only',page.status_code==200 and PriceDraftRevision.objects.count()==n and any('action' in f for f in Forms(page.content.decode()).forms))
        check('prepare cannot bypass CSRF',client.post(url(key),{'action':'prepare'}).status_code==403)
        token=client.cookies['cost_registry_csrf'].value
        result=client.post(url(key),{'action':'prepare','csrfmiddlewaretoken':token});draft=PriceDraftRevision.objects.filter(candidate_key=key).latest('revision')
        check('prepare creates only awaiting program state',result.status_code==302 and draft.snapshot['real_review']['status']=='AWAITING_HUMAN_REVIEW' and draft.snapshot['real_review']['actor_kind']=='program_preparation')
        check('preparation repeat is idempotent',prepare_candidate(rk,key).id==draft.id and PriceDraftRevision.objects.count()==n+1)
        page=client.get(url(key));form=Forms(page.content.decode()).review()
        check('16 original fields and proofs present',all(k+'_'+s in form for k in REVIEW_FIELDS for s in ['value','state','proof','reason']))
        check('no background facts inferred',all(draft.snapshot['real_review']['fields'][k]['state']=='unknown' for k in ['tax_basis','supply_mode','business_date','currency']))
        check('new exclusion cannot bypass attestation',client.post(url(key),{**form,'disposition':'exclude','reason':'隔离测试，非生产排除'}).status_code==400)
        check('exclusion needs reason',client.post(url(key),{**form,'disposition':'exclude','human_checked':'yes','reason':''}).status_code==400)
        data={**form,'reason':'仅真实副本验证待核保存，不代表真人工程判断。','human_checked':'yes'}
        result=client.post(url(key),data);saved=PriceDraftRevision.objects.filter(candidate_key=key).latest('revision')
        check('native partial remains needs review',result.status_code==302 and saved.snapshot['real_review']['status']=='NEEDS_REVIEW')
        check('native revision and audit agree',saved.actor==rk and AuditEvent.objects.filter(entity_id=saved.id,actor=rk,operation='price.real_loop.human_review').exists())
        check('same submitted key no duplicate writes',client.post(url(key),data).status_code==302 and PriceDraftRevision.objects.filter(candidate_key=key).count()==2)
        stale={**data,'idempotency_key':str(uuid.uuid4())};check('stale save is blocked',client.post(url(key),stale).status_code==409)
        page=client.get(url(key));form=Forms(page.content.decode()).review()
        result=client.post(url(key),{**form,'disposition':'exclude','reason':'仅隔离副本验证EXCLUDED：真实业务排除原因须RK在原库另行判断。','human_checked':'yes','save_next':'yes'})
        excluded=PriceDraftRevision.objects.filter(candidate_key=key).latest('revision')
        check('EXCLUDED persists with reason and predecessor',result.status_code==302 and excluded.snapshot['real_review']['status']=='EXCLUDED' and excluded.snapshot['real_review']['reason'] and excluded.supersedes_id==saved.id)
        check('save next moves inside same contract',result.url==url('F2221-BOQ-r9'))
        new=Client();new.force_login(rk);reopened=new.get(url(key));check('reopen exclusion and history retained',reopened.context['current']['status']=='EXCLUDED' and len(reopened.context['history'])==3 and 'selected>EXCLUDED' in reopened.content.decode())
        check('excluded not used for historical query',client.get('/historical-cases/',{'q':'A座 装修恢复 天棚'}).context['result']['price_count']==1)
        # Scan: only existing file/page evidence; no OCR or invented field facts.
        key='F3529-3.10';prepare_candidate(rk,key,preparer=parser)
        page=client.get(url(key));form=Forms(page.content.decode()).review()
        check('scan summary clearly labelled',page.status_code==200 and '扫描辅助摘录' in page.content.decode())
        token=client.cookies['cost_registry_csrf'].value;form['csrfmiddlewaretoken']=token
        result=client.post(url(key),{**form,'reason':'仅隔离验证扫描未决问题保存。','human_checked':'yes'})
        scan=PriceDraftRevision.objects.filter(candidate_key=key).latest('revision')
        check('scan saves needs review no false confirmation',result.status_code==302 and scan.snapshot['real_review']['status']=='NEEDS_REVIEW' and all(f['state']!='confirmed' for f in scan.snapshot['real_review']['fields'].values()))
        page=client.get(url(key));form=Forms(page.content.decode()).review()
        check('scan invented confirmed price rejected',client.post(url(key),{**form,'unit_price_raw_state':'confirmed','reason':'仅隔离验证不得伪签。','human_checked':'yes'}).status_code==400)
        pid=page.context['candidate']['source_evidence_id'];number=page.context['candidate']['row_locator']['page']
        image=client.get('/evidence/'+pid+'/page/',{'page':number});check('scan existing PDF page accessible',image.status_code==200);image.close()
        fields=copy.deepcopy(scan.snapshot['real_review']['fields']);fields['unit_price_raw'].update(value=None,state='unknown',evidence_id=None,locator={})
        from backend.core.validation import canonical_digest
        payload={'base_sha256':canonical_digest(scan.snapshot['origin']),'expected_revision_id':str(scan.id),'idempotency_key':str(uuid.uuid4()),'fields':fields,'unresolved':['隔离测试真实未决，非业务确认。'],'reason':'隔离验证未知保持未知。','human_checked':True}
        unknown=save_review(rk,key,payload);check('unknown remains null after scan save',unknown.snapshot['real_review']['fields']['unit_price_raw']['value'] is None)
        from backend.pricing.history_query import confirmed_records
        check('only original human confirmed fact remains searchable',[r['candidate_id'] for r in confirmed_records(rk)]==['F2218-BOQ-r9'])
        report=quality_report(rk);check('live report is partial with denominator one',report['phase']=='IN_PROGRESS' and report['completeness']['unit_price_raw']['denominator']==1)
        check('tax supply and date do not inflate percentages',all(report['completeness'][k]['explicit']==0 for k in ['tax_basis','supply_mode','business_date']))
        check('all original files and scan page bounds backtrace separately',report['original_backtrace']=={'accessible':345,'denominator':345,'rate':100.0})
        check('no forced similarity single historical contract',all(g['status']=='INSUFFICIENT_SAMPLE' for g in report['comparison_readiness']))
        check('report HTML and JSON run',client.get('/human-review-batch/report/').status_code==200 and client.get('/human-review-batch/report/',{'format':'json'}).json()['total']==345)
        # Exercise positive confirmation using actual explicit row values, in the copy only.
        positive='F2218-BOQ-r10';prepare_candidate(rk,positive,preparer=parser)
        page=client.get(url(positive));form=Forms(page.content.decode()).review()
        from backend.pricing.real_loop import CORE_FIELDS
        for f in CORE_FIELDS:form[f+'_state']='confirmed'
        result=client.post(url(positive),{**form,'human_checked':'yes','reason':'仅隔离真实副本验证已知价格字段保存；不是生产人工确认。'})
        check('native HUMAN_CONFIRMED still saves without invented tax or date',result.status_code==302 and client.get(url(positive)).context['current']['status']=='HUMAN_CONFIRMED' and client.get(url(positive)).context['current']['fields']['tax_basis']['value'] is None)
        check('new copy confirmation can be queried but needs review excluded cannot',set(r['candidate_id'] for r in confirmed_records(rk))=={'F2218-BOQ-r9',positive})
        check('unprepared outside freeze blocked',client.get(url('F9999-not-in-batch')).status_code==404)
        wrong=Client();wrong.force_login(parser);check('other account cannot use RK batch',wrong.get('/human-review-batch/').status_code==409 and wrong.get(url('F2221-BOQ-r8')).status_code==409)
        blocked('cannot prepare outside freeze',lambda:prepare_candidate(rk,'F9999-not-in-batch'))
        # Audit package closure is tested on the small 43-row real source package in isolation.
        cid=next(p['id'] for p in progress(rk)['packages'] if p['total']==43)
        p=next(p for p in progress(rk)['packages'] if p['id']==cid)
        check('incomplete package check rejected',client.post('/human-review-batch/',{'contract_id':cid,'result_sha256':p['result_sha256'],'human_checked':'yes','reason':'隔离测试','csrfmiddlewaretoken':token}).status_code==409)
        for row in p['rows']:
            prep=prepare_candidate(rk,row['id'],preparer=parser)
            draft=PriceDraftRevision.objects.filter(candidate_key=row['id']).latest('revision');meta=draft.snapshot['real_review']
            saved=save_review(rk,row['id'],{'base_sha256':canonical_digest(draft.snapshot['origin']),
                'expected_revision_id':str(draft.id),'idempotency_key':str(uuid.uuid4()),
                'fields':meta['fields'],'unresolved':meta['unresolved'],'disposition':'exclude','human_checked':True,
                'reason':'仅隔离真实副本验证合同包关闭；不是生产排除决定。'})
            assert saved.snapshot['real_review']['status']=='EXCLUDED'
        p=next(p for p in progress(rk)['packages'] if p['id']==cid)
        check('43 real copy rows can all express excluded',p['complete'] and p['counts']['EXCLUDED']==43)
        body={'contract_id':cid,'result_sha256':p['result_sha256'],'human_checked':'yes','reason':'隔离副本汇总验收，不代表生产业务决定。','csrfmiddlewaretoken':token}
        result=client.post('/human-review-batch/',body);check('package human check saves audit',result.status_code==302 and next(p for p in progress(rk)['packages'] if p['id']==cid)['check'] is not None)
        n=AuditEvent.objects.count();check('package check repeat has no duplicate',client.post('/human-review-batch/',body).status_code==302 and AuditEvent.objects.count()==n)
        row=p['rows'][0];page=client.get(url(row['id']));f=Forms(page.content.decode()).review();client.post(url(row['id']),{**f,'human_checked':'yes','reason':'隔离副本再次核对，不代表生产业务决定。'})
        check('later revision invalidates package check',next(p for p in progress(rk)['packages'] if p['id']==cid)['check'] is None)
        # Frozen candidate mapping changes must block instead of silently moving the record.
        from backend.pricing.package import load_package,write_package
        data=load_package(temp/'price-candidates');data['records'][0]['stage']='changed-by-isolated-test'
        write_package(temp/'price-candidates',data);changed=progress(rk)
        check('changed frozen packet blocked in denominator',changed['rows'][next(i for i,r in enumerate(changed['rows']) if r['id']==data['records'][0]['id'])]['status']=='BLOCKED' and len(changed['rows'])==345)
        check('changed packet cannot be prepared',client.get(url(data['records'][0]['id'])).status_code==409)
    finally:
        connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('real business rows accounts and demo unchanged by tests',capture('registry')==baseline['registry'] and capture('demo')==baseline['demo'])
report={'passed':len(checks),'checks':checks,'scope':'disposable actual registry copy; no production human submissions or exclusions'}
(OUT/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_human_writes':0}))

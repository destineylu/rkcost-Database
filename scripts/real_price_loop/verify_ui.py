"""Compact UI preserves the exact real review form and unchanged save service."""
import copy, hashlib, json, os, shutil, sqlite3, sys, tempfile
from contextlib import closing, ExitStack
from html.parser import HTMLParser
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connections
from django.template import engines
from django.test import Client,override_settings
from django.test.utils import setup_test_environment
from backend.core.models import PriceDraftRevision,AuditEvent
from backend.pricing.real_loop import REVIEW_FIELDS
from scripts.authority_service.state import capture
OUT=ROOT/'docs/human-review-ui';checks=[]
baseline=json.loads((OUT/'baseline.json').read_text(encoding='utf-8'))

def check(name,ok):
    assert ok,name
    checks.append({'check':name,'passed':True})
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

class Forms(HTMLParser):
    """Read successful controls, including controls inside closed details."""
    def __init__(self,html):
        super().__init__(convert_charrefs=True);self.forms=[];self.current=None;self.control=None;self.option=None
        self.feed(html.replace('\r\n','\n').replace('\r','\n'))
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='form':self.current={};self.forms.append(self.current)
        if self.current is None:return
        if tag=='input' and a.get('name') and a.get('type') not in ['checkbox','submit']:
            self.current[a['name']]=a.get('value','')
        if tag in ['textarea','select'] and a.get('name'):
            self.control={'tag':tag,'name':a['name'],'value':'','selected':False,'first':None}
        if tag=='option' and self.control:
            self.option=a
            if self.control['first'] is None:self.control['first']=a.get('value','')
            if 'selected' in a:self.control['value']=a.get('value','');self.control['selected']=True
    def handle_data(self,text):
        if self.control and self.control['tag']=='textarea':self.control['value']+=text
    def handle_endtag(self,tag):
        if tag in ['textarea','select'] and self.control:
            self.current[self.control['name']]=self.control['value'] if tag=='textarea' or self.control['selected'] else self.control['first']
            self.control=None
        if tag=='form':self.current=None
    def review(self):return next(f for f in self.forms if 'base_sha256' in f)

check('all real backend logic and migrations are byte-identical',all(sha(ROOT/p)==v for p,v in baseline['protected_code'].items()))
check('production business rows unchanged before UI validation',capture('registry')==baseline['registry'])
setup_test_environment()
with tempfile.TemporaryDirectory(prefix='rk-human-ui-') as folder,ExitStack() as cleanup:
    cleanup.callback(connections.close_all);temp=Path(folder)
    with closing(sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as dest:db.backup(dest)
    shutil.copytree(ROOT/'runtime/registry/price-candidates',temp/'price-candidates')
    shutil.copytree(ROOT/'runtime/registry/evidence',temp/'evidence')
    connections.close_all();connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        rk=get_user_model().objects.get(username='RK');client=Client(enforce_csrf_checks=True);client.force_login(rk)
        expected={k+'_'+suffix for k in REVIEW_FIELDS for suffix in ['value','state','proof','reason']}
        for key,status in [('F2218-BOQ-r9','HUMAN_CONFIRMED'),('F2141-BOQ-r9','NEEDS_REVIEW')]:
            url='/price-candidates/'+key+'/human-review/';page=client.get(url);body=page.content.decode();ctx=page.context[0].flatten()
            old=engines['django'].from_string(baseline['old_template']).render(ctx,request=page.wsgi_request)
            newform=Forms(body).review();oldform=Forms(old).review()
            check(key+' exact same successful form controls and values',newform==oldform and expected<=set(newform))
            check(key+' all 16 fields present once in compact table',body.count('class="review-field')==16 and all(body.count('id="'+k+'_value"')==1 for k in REVIEW_FIELDS))
            check(key+' history and all original proof choices retained',ctx['current']['status']==status and '修订ID' in body and all('/evidence/'+p['id']+'/' in body for p in ctx['proofs']))
            n=PriceDraftRevision.objects.count();a=AuditEvent.objects.count()
            check(key+' missing human attestation still rejected',client.post(url,{**newform,'reason':'隔离UI验证，不是生产决定。'}).status_code==400 and PriceDraftRevision.objects.count()==n)
            original=copy.deepcopy(ctx['current'])
            saved=client.post(url,{**newform,'reason':'隔离真实副本验证UI表单等价，不是生产业务确认。','human_checked':'yes'})
            latest=PriceDraftRevision.objects.filter(candidate_key=key).latest('revision')
            check(key+' save status unchanged',saved.status_code==302 and latest.snapshot['real_review']['status']==status)
            def normalize(fields):
                v=copy.deepcopy(fields)
                for f in v.values():
                    if isinstance(f['value'],str):f['value']=f['value'].replace('\r\n','\n').replace('\r','\n')
                return v
            check(key+' all values judgments locators unknowns preserved',normalize(latest.snapshot['real_review']['fields'])==normalize(original['fields']))
            check(key+' exactly one revision and one actor-linked audit',PriceDraftRevision.objects.count()==n+1 and AuditEvent.objects.count()==a+1 and AuditEvent.objects.filter(entity_id=latest.id,actor=rk).exists())
            fresh=Client();fresh.force_login(rk);reopened=fresh.get(url)
            check(key+' reopen and before-after history agree',reopened.status_code==200 and reopened.context['latest'].id==latest.id and reopened.context['history'][0]['before']==original)
            for pid in {reopened.context['candidate']['source_evidence_id'],original['fields']['project_contract']['evidence_id']}:
                check(key+' existing evidence accessible '+pid,fresh.get('/evidence/'+pid+'/').status_code==200)

        key='F2146-BOQ-r12';url='/price-candidates/'+key+'/human-review/';page=client.get(url);body=page.content.decode();form=Forms(body).review()
        check('HVAC unknown spec and both real numeric strings visible',form['specification_state']=='unknown' and form['specification_value']=='' and '142.11000000000001' in body and '142.11' in body)
        check('real numeric difference highlighted with details open', 'has-conflict' in body and 'class="review-basis" open' in body)
        n=PriceDraftRevision.objects.count()
        edit={**form,'unit_price_raw_value':'142.11','unit_price_raw_state':'confirmed','reason':'隔离UI验证：实际词元差异更正路径，不是生产人工解释。','human_checked':'yes'}
        check('numeric correction without reason still rejected',client.post(url,edit).status_code==400 and PriceDraftRevision.objects.count()==n)
        edited=client.post(url,{**edit,'unit_price_raw_reason':'仅隔离验证：采用真实旧摘录142.11，生产业务解释须真人另行判断。'})
        latest=PriceDraftRevision.objects.filter(candidate_key=key).latest('revision');reopened=client.get(url)
        check('real difference correction saves with NEEDS_REVIEW and unknown spec',edited.status_code==302 and latest.snapshot['real_review']['status']=='NEEDS_REVIEW' and latest.snapshot['real_review']['fields']['specification']['value'] is None)
        check('modified visual state and original raw token kept', 'has-modification' in reopened.content.decode() and '修改原值' in reopened.content.decode() and latest.supersedes.snapshot['real_review']['fields']['unit_price_raw']['value']=='142.11000000000001')
        check('correction reason and audit remain intact',latest.snapshot['real_review']['fields']['unit_price_raw']['reason'] and AuditEvent.objects.filter(entity_id=latest.id,actor=rk).exists())
        check('historical query still uses confirmed real price only',client.get('/historical-cases/',{'q':'A座 装修恢复 天棚'}).context['result']['price_count']==1)
    connections.close_all()
check('production core accounts permissions and demo untouched',capture('registry')==baseline['registry'] and capture('demo')==baseline['demo'])
check('protected backend remains byte-identical after verification',all(sha(ROOT/p)==v for p,v in baseline['protected_code'].items()))
sources=json.loads((ROOT/'docs/real-price-step-2/source-baseline.json').read_text(encoding='utf-8'))
check('27 originals and controlled copies untouched',all(sha(v['original_path'])==v['original_sha256'] and sha(ROOT/'runtime/registry/evidence'/v['storage_key'])==v['sha256'] for v in sources.values()))
(OUT/'verification.json').write_text(json.dumps({'passed':len(checks),'checks':checks,'real_records':['F2218-BOQ-r9','F2141-BOQ-r9','F2146-BOQ-r12'],'scope':'exact old/new form equality and saves in temporary real copy; no production human submissions'},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_business_writes':0},ensure_ascii=False))

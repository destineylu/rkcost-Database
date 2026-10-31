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

setup_test_environment();before={'registry':capture('registry'),'demo':capture('demo')}
with tempfile.TemporaryDirectory(prefix='rk-real-exception-') as folder:
    temp=Path(folder)
    with closing(sqlite3.connect(settings.DATABASES['default']['NAME'])) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as target:db.backup(target)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    original_name=connections['default'].settings_dict['NAME'];connections.close_all()
    connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    try:
      with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        rk=get_user_model().objects.get(username='RK');file=load_file(rk,'F2219');client=Client();client.force_login(rk)
        payload=clone_payload(file,rk);post={'context_token':sign(file['token']),'method':'cents','edits_json':'{}','background_checked':'yes'}
        for k,f in payload['shared'].items():
            for suffix,source in [('value','value'),('state','state'),('proof','evidence_id'),('reason','reason')]:post[k+'_'+suffix]=f[source] or ''
        pages=[client.post('/human-review-files/F2219/',{**post,'action':'exception:F2219-BOQ-r'+str(n)}) for n in [8,10,35]]
        check('independent real exception tabs open from same background',all(p.status_code==200 for p in pages))
        count=PriceDraftRevision.objects.count();audits=AuditEvent.objects.count()
        for p in pages:
            data={'exception_token':Hidden(p.content.decode()).values['exception_token'],'ordinary_checked':'yes','human_checked':'yes',
                'reason':'仅真实副本验证多条独立待核，非生产业务核定。','unresolved':'仍待工程判断，未确认条件保持未知。','disposition':'review'}
            for f in p.context['exceptions']:
                data.update({f['key']+'_value':f['value'] or '',f['key']+'_state':'unknown' if f['value'] is None else 'needs_review',f['key']+'_reason':'未解决的原文疑点保留，不补造。'})
            result=client.post('/human-review-files/F2219/exception/save/',data)
            check(p.context['row']['id']+' independent save survives another row change',result.status_code==200 and result.context['result'].snapshot['real_review']['status']=='NEEDS_REVIEW')
        check('three independent row revisions and audits',PriceDraftRevision.objects.count()==count+3 and AuditEvent.objects.count()==audits+3)
        current=load_file(rk,'F2219');r35=next(r for r in current['rows'] if r['id'].endswith('r35'))
        check('missing real price stays unknown after focused save',r35['meta']['fields']['unit_price_raw']['state']=='unknown' and r35['meta']['fields']['unit_price_raw']['value'] is None)
        check('untouched neighbour remains awaiting',next(r for r in current['rows'] if r['id'].endswith('r9'))['status']=='AWAITING_HUMAN_REVIEW')
    finally:
        connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('production and demo untouched',capture('registry')==before['registry'] and capture('demo')==before['demo'])
(OUT/'exception-update/independent-save-verification.json').write_text(json.dumps({'passed':len(checks),'checks':checks,'production_human_writes':0},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_human_writes':0}))

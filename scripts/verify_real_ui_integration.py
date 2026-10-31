"""Read-only registry receipts; HTTP checks never submit business forms."""
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'runtime/real-ui-integration'
OUT.mkdir(exist_ok=True)

def receipt():
    db=sqlite3.connect((ROOT/'runtime/registry/registry.sqlite3').as_uri()+'?mode=ro',uri=True)
    result={}
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        if table in ('django_session','sqlite_sequence'):continue
        columns=[r[1] for r in db.execute(f'PRAGMA table_info("{table}")') if not (table=='auth_user' and r[1]=='last_login')]
        select=','.join('"'+c+'"' for c in columns)
        rows=sorted([json.dumps(row,ensure_ascii=False,default=str) for row in db.execute(f'SELECT {select} FROM "{table}"')])
        result[table]={'rows':len(rows),'sha256':hashlib.sha256('\n'.join(rows).encode()).hexdigest()}
    db.close()
    return result

if sys.argv[-1]=='before':
    (OUT/'before.json').write_text(json.dumps(receipt(),indent=2),encoding='utf-8')
    db=sqlite3.connect((ROOT/'runtime/registry/registry.sqlite3').as_uri()+'?mode=ro',uri=True)
    print('users',db.execute('SELECT id,username,is_active,is_staff,is_superuser FROM auth_user').fetchall())
    print('quotes',db.execute('SELECT id,owner_id,name FROM quotation_quotedraft').fetchall())
    sys.exit()

sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry'
isolated=sys.argv[-1]=='isolated'
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_quote_restore' if isolated else 'backend.settings_workbench'
import django
django.setup()
from django.contrib.auth.models import User
from backend.quotation import services
from django.conf import settings
from django.test import Client
from html.parser import HTMLParser
class Links(HTMLParser):
    def __init__(self):super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=='a':self.links.extend(v for k,v in attrs if k=='href')

checks=[]
def check(name,ok,actual):checks.append({'name':name,'pass':bool(ok),'actual':actual})
if isolated:
    import uuid
    assert settings.DATABASES['default']['NAME']==ROOT/'runtime/ui-quote-restore/quotation/isolated-quotation.sqlite3'
    actor=User.objects.get(username='e2e-v3-reader')
    c=Client(HTTP_HOST='127.0.0.1');c.force_login(actor)
    response=c.post('/quotations/',{'name':'DEMO ONLY — REAL UI integration '+str(uuid.uuid4())[:8]})
    check('isolated HTTP creation',response.status_code==302,response.status_code)
    path=response['Location']
    from backend.quotation.models import QuoteDraft
    q=QuoteDraft.objects.get(pk=path.split('/')[2])
    rows=services.search(actor,'DEMOWF')
    rows=sorted(rows,key=lambda r:float(r['unit_price']))
    def post(data):
        q.refresh_from_db()
        return c.post(path,{'version':q.version,**data},HTTP_X_REQUESTED_WITH='XMLHttpRequest')
    response=post({'action':'reference','revision_id':rows[0]['revision_id']})
    check('isolated HTTP reference',response.status_code==200,response.status_code)
    line=q.lines.get()
    response=post({'action':'save','qty_'+str(line.id):'2.5','discipline_'+str(line.id):'hvac'})
    check('isolated Decimal calculation/save',response.status_code==200 and services.summary(q)['total']=='300.00',services.summary(q)['total'])
    c.logout();c.force_login(actor)
    check('isolated reopen after relogin',c.get(path).status_code==200 and '300.00' in c.get(path).content.decode(),services.summary(q)['total'])
    response=post({'action':'save','qty_'+str(line.id):'4','discipline_'+str(line.id):'hvac'})
    check('isolated edit',response.status_code==200 and services.summary(q)['total']=='480.00',services.summary(q)['total'])
    q.refresh_from_db()
    response=c.post(path+'add/?replace='+str(line.id),{'action':'replace','replace':str(line.id),'version':q.version,'revision_id':rows[1]['revision_id']})
    check('isolated replace',response.status_code==302 and services.summary(q)['total']=='720.00',services.summary(q)['total'])
    response=post({'action':'remove:'+str(line.id)})
    check('isolated delete',response.status_code==200 and q.lines.count()==0 and services.summary(q)['total']=='0.00',services.summary(q)['total'])
    denied=User.objects.get(username='e2e-v3-loader')
    check('no source grants yields no references',services.search(denied)==[],[])
    check('unreviewed price excluded',all(r['candidate_id']!='ISOLATED_TEST_ONLY-U' for r in services.search(actor)),[r['candidate_id'] for r in rows])
    for name in ['e2e-v3-reader','e2e-v3-reviewer']:
        c.force_login(User.objects.get(username=name))
        for path in ['/','/quotations/','/help/','/catalog/']:
            response=c.get(path);p=Links();p.feed(response.content.decode())
            check(name+' role UI '+path,response.status_code==200 and '/quotations/' in p.links,response.status_code)
    report={'checks':checks,'pass':sum(c['pass'] for c in checks),'total':len(checks),'database':str(settings.DATABASES['default']['NAME'])}
    (OUT/'isolated-acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False));sys.exit()
actor=User.objects.get(username='RK')
check('runtime registry configuration',settings.WORKBENCH_MODE=='registry' and settings.DATABASES['default']['NAME']==ROOT/'runtime/registry/registry.sqlite3',str(settings.DATABASES['default']['NAME']))
rows=services.search(actor,'风机盘管','hvac')
check('live approved authorized fan-coil search',any(r['candidate_id']=='F2219-BOQ-r8' for r in rows),[r['candidate_id'] for r in rows])
check('empty keyword allowed',len(services.search_page(actor)['rows'])>0,'authorized current page')
check('no-match search empty',services.search(actor,'INTEGRATION_NO_MATCH_20261011','hvac')==[],[])
import requests
import re
base='http://127.0.0.1:8875'
network=requests.Session()
login_page=network.get(base+'/login/')
credentials=json.loads((ROOT/'runtime/registry/login-RK.json').read_text(encoding='utf-8'))
csrf=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',login_page.text).group(1)
login_response=network.post(base+'/login/',data={'username':credentials['username'],'password':credentials['password'],'csrfmiddlewaretoken':csrf})
check('live 8875 RK login',login_response.status_code==200 and '退出' in login_response.text,login_response.status_code)
class NetworkClient:
    def get(self,path):return network.get(base+path)
client=NetworkClient()
from backend.quotation.models import QuoteDraft
quote=QuoteDraft.objects.filter(owner=actor).first()
paths=['/','/requests/','/catalog/','/historical-cases/?q=风机盘管','/price-candidates/','/quotations/','/help/','/demo/framework/']
if quote:paths += [f'/quotations/{quote.id}/?q=风机盘管&profession=hvac',f'/quotations/{quote.id}/add/?q=风机盘管&profession=hvac',f'/quotations/{quote.id}/?q=INTEGRATION_NO_MATCH_20261011&profession=hvac&fragment=search']
for path in paths:
    response=client.get(path);html=response.content.decode()
    parser=Links();parser.feed(html)
    bad=[u for u in parser.links if '127.0.0.1:8767' in u or '127.0.0.1:8895' in u]
    check('RK GET '+path,response.status_code==200 and not bad,{'status':response.status_code,'cross_port_links':bad})
    if path=='/':check('six-module new home','完整功能目录' in html and '写字楼造价智能参考与结算系统' in html and 'href="/quotations/"' in html,'new home local quotation link')
    if path=='/quotations/':check('create form visible','建立报价草稿' in html,'GET only; no creation')
    if path.startswith('/quotations/') and 'q=风机盘管' in path:check('quote search/reference entry visible','风机盘管' in html and ('引用' in html),response.status_code)
for r in rows:
    response=client.get('/evidence/'+r['row_evidence_id']+'/')
    check('source evidence '+r['candidate_id'],response.status_code==200,response.status_code)
    r.pop('context',None)
before=json.loads((OUT/'before.json').read_text())
after=receipt()
check('all business/auth/grant/audit tables unchanged excluding login timestamp and sessions',before==after,[t for t in after if after[t]!=before.get(t)])
report={'checks':checks,'pass':sum(c['pass'] for c in checks),'total':len(checks),'search':rows,'quote_id':str(quote.id) if quote else None,'before':before,'after':after}
(OUT/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print(json.dumps({'pass':report['pass'],'total':report['total'],'quote_id':report['quote_id'],'failures':[c for c in checks if not c['pass']]},ensure_ascii=False))

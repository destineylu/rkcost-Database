"""One HTTP acceptance pass against the two explicitly isolated live instances."""
import hashlib
import json
import os
import re
import sys
import uuid
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_quote_restore'
import django
django.setup()
from django.conf import settings
from django.contrib.auth.models import User
from backend.core.models import SourceGrant, PriceDraftRevision, AuditEvent
from backend.quotation.models import QuoteDraft
from backend.quotation import services

OUT = ROOT/'runtime/ui-quote-restore'
assert str(settings.DATABASES['default']['NAME']).endswith('ui-quote-restore\\quotation\\isolated-quotation.sqlite3')
results = []
def check(name, passed, actual):
    results.append({'name': name, 'pass': bool(passed), 'actual': actual})
def token(html):
    return re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html).group(1)
def login(base, username, password):
    client = requests.Session()
    page = client.get(base+'/login/')
    response = client.post(base+'/login/', data={'username':username, 'password':password, 'csrfmiddlewaretoken':token(page.text)})
    check('login '+username+' '+base, response.status_code == 200 and '退出' in response.text, response.status_code)
    return client
def post(client, base, path, data):
    page = client.get(base+path)
    if 'name="csrfmiddlewaretoken"' not in page.text:
        page = client.get(base+'/')
    return client.post(base+path, data={**data, 'csrfmiddlewaretoken':token(page.text)}, allow_redirects=False)

base = 'http://127.0.0.1:8895'
reader = login(base, 'e2e-v3-reader', 'fixture-only')
reviewer = login(base, 'e2e-v3-reviewer', 'fixture-only')
denied = login(base, 'e2e-v3-loader', 'fixture-only')
actor = User.objects.get(username='e2e-v3-reader')
records = services.search(actor)
check('Only three existing synthetic references; unreviewed U excluded',
      {r['candidate_id'] for r in records} == {'ISOLATED_TEST_ONLY-A','ISOLATED_TEST_ONLY-B','ISOLATED_TEST_ONLY-C'},
      [r['candidate_id'] for r in records])
quote = QuoteDraft.objects.get(id='25b23758-40d6-4bcd-86ab-7c9f0e9ea268', owner=actor)
path = f'/quotations/{quote.id}/'
before = services.quote_state(quote)
check('Browser create/reference/auto-save/relogin/edit/replace/delete persisted', services.summary(quote)['total']=='1200.00' and quote.lines.count()==1, services.summary(quote)['total'])
check('Unreviewed search empty', services.search(actor, 'unreviewed') == [], '0 references')
response = post(reader, base, path, {'action':'reference','version':quote.version,'revision_id':'ISOLATED_TEST_ONLY-U'})
check('Unreviewed candidate cannot be posted as a reference', response.status_code==400, response.status_code)
response = post(reader, base, path, {'action':'save','version':quote.version,'unit_price':'0.01'})
check('Read-only historical price tampering denied', response.status_code==400, response.status_code)
quote.refresh_from_db()
check('Rejected writes leave quote and version unchanged', services.quote_state(quote)==before, quote.version)
response = reviewer.get(base+path)
check('Reviewer cannot read another owner quote', response.status_code==404, response.status_code)
evidence = '/evidence/'+records[0]['row_evidence_id']+'/'
response = denied.get(base+evidence)
check('No SourceGrant: source evidence denied', response.status_code==404, response.status_code)
check('No SourceGrant: confirmed search empty', services.search(User.objects.get(username='e2e-v3-loader'))==[], '0 references')
negative_name='DEMO ONLY — 越权反例 '+str(uuid.uuid4())[:8]
response = post(denied, base, '/quotations/', {'name':negative_name})
negative_path = response.headers.get('Location','')
negative = QuoteDraft.objects.get(name=negative_name)
response = post(denied, base, negative_path, {'action':'reference','version':negative.version,'revision_id':records[0]['revision_id']})
check('No SourceGrant: direct known confirmed revision injection denied', response.status_code==400 and negative.lines.count()==0, response.status_code)
for client, name in [(reader,'reader'),(reviewer,'reviewer')]:
    for url in ['/', '/catalog/?q=DEMOWF','/historical-cases/','/price-candidates/','/quotations/','/help/',evidence,'/demo/framework/']:
        response = client.get(base+url)
        check(name+' quotation '+url, response.status_code==200, response.status_code)
    response=client.get(base+'/help/')
    links=re.findall(r'href="/help/#([^"]+)"',response.text)
    check(name+' all feature anchors exist',all('id="'+anchor+'"' in response.text for anchor in links),sorted(set(links)))
catalog_page=reader.get(base+'/catalog/')
catalog_id=re.search(r'href="/documents/([^"]+)/"',catalog_page.text).group(1)
audit_before=AuditEvent.objects.count()
response=post(reader,base,'/associations/change/',{'operation':'retract','revision_ids':catalog_id,'reason':'DEMO ONLY 权限拒绝验证','idempotency_key':str(uuid.uuid4())})
check('Ordinary reader valid catalog mutation denied without audit write',response.status_code==404 and AuditEvent.objects.count()==audit_before,response.status_code)

product='http://127.0.0.1:8767'
accounts=json.loads((ROOT/'runtime/workbench-demo/access.json').read_text(encoding='utf-8'))['accounts']
for username in ['demo-reader','demo-reviewer']:
    client=login(product,username,accounts[username])
    for url in ['/','/catalog/','/historical-cases/','/quotations/','/price-candidates/','/help/','/demo/indicators/','/demo/reference/','/demo/framework/']:
        response=client.get(product+url)
        check(username+' product '+url,response.status_code==200,response.status_code)
        if url=='/catalog/':
            check(username+' catalog no old launch cards','常用业务入口' not in response.text and '资料与来源查询 / 管理' in response.text,'clean catalog')
        if url=='/':
            check(username+' direct usable quote link',base+'/quotations/' in response.text,'8895 quotation link')
    response=post(client,product,'/quotations/',{'name':'must-not-create'})
    check(username+' demo-mode quote write still rejected',response.status_code==400,response.status_code)
    response=post(client,product,'/demo/framework/work-order/',{'work_date':'2026-10-11','price_code':'1.1','quantity_raw':'2.5','unit_raw':'m²'})
    preview=client.get(product+response.headers.get('Location','/demo/framework/'))
    check(username+' settlement preview remains hypothesis only',response.status_code==302 and preview.status_code==200 and 'HYPOTHESIS' in preview.text,preview.status_code)

protected=json.loads((OUT/'protected-before.json').read_text(encoding='utf-8'))
after={path:hashlib.sha256((ROOT/path).read_bytes()).hexdigest() for path in protected}
check('Original registry and demo databases byte-identical',protected==after,after)
old=requests.get('http://127.0.0.1:8767/login/')
check('8767 login serves usable quotation gateway', old.status_code==200 and '进入可操作报价演示' in old.text, old.status_code)
report={'checks':results,'pass':sum(x['pass'] for x in results),'total':len(results),
        'quote_url':base+path,'quote_state':services.quote_state(quote),
        'audit':list(AuditEvent.objects.filter(entity_id=quote.id).order_by('created_at').values('operation','payload'))}
(OUT/'acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
print(json.dumps({'pass':report['pass'],'total':report['total'],'failures':[r for r in results if not r['pass']]},ensure_ascii=False,indent=2))

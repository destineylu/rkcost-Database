"""Bounded workload on explicitly isolated copied Registry; no real approvals."""
import os,sys,json,time,secrets,re,io,statistics
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
isolated=ROOT/'tmp/operations-hardening/rehearsal'
os.environ['RONGKE_OPERATIONS_ISOLATION']=str(isolated);os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_managed_local';os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from django.conf import settings
assert Path(settings.DATABASES['default']['NAME']).resolve()==(isolated/'registry.sqlite3').resolve()
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from backend.quotation import services as q
from backend.quotation.models import QuoteDraft
from backend.quotation.export import export_quote
from backend.core.models import PricePublication,ReviewDecision,SettlementDraft
import requests
from openpyxl import load_workbook
before={m.__name__:m.objects.count() for m in [PricePublication,ReviewDecision,SettlementDraft]}
actors=[]
for i in range(4):
    name='ops-isolated-'+secrets.token_hex(4);password=secrets.token_urlsafe(24)
    actor=get_user_model().objects.create_user(name,password=password)
    draft=q.create(actor,'模拟运维并发验收 '+str(i),notes='隔离测试，不是真实工程报价')
    actors.append((actor.pk,name,password,draft.pk))
def write_one(data):
    close_old_connections();actor=get_user_model().objects.get(pk=data[0]);draft=QuoteDraft.objects.get(pk=data[3]);durations=[]
    for n in range(20):
        start=time.monotonic();q.manual_add(actor,draft.pk,draft.version,name='模拟项目'+str(n),specification='仅技术并发验证',unit='台',quantity='2',unit_price='12.34',discipline='other')
        durations.append(time.monotonic()-start);draft.refresh_from_db()
    result=q.summary(draft);assert result['total']=='493.60',result['total']
    book=load_workbook(io.BytesIO(export_quote(draft)),data_only=False);book.close();close_old_connections()
    return durations
start=time.monotonic()
with ThreadPoolExecutor(max_workers=4) as pool:latencies=[v for run in pool.map(write_one,actors) for v in run]
write_seconds=time.monotonic()-start
# A simultaneous stale-version save must never overwrite a winning update.
draft=QuoteDraft.objects.get(pk=actors[0][3]);old_version=draft.version
line_ids=list(draft.lines.values_list('id',flat=True))
def conflict_save(quantity):
    close_old_connections();actor=get_user_model().objects.get(pk=actors[0][0])
    try:
        q.edit(actor,draft.pk,old_version,{str(i):{'quantity':quantity,'discipline':'other'} for i in line_ids})
        return 'saved'
    except Exception as exc:
        from backend.ingestion.storage import IngestionError
        if not isinstance(exc,IngestionError):raise
        return 'stale_rejected'
    finally:close_old_connections()
with ThreadPoolExecutor(max_workers=2) as pool:conflicts=list(pool.map(conflict_save,['3','4']))
assert sorted(conflicts)==['saved','stale_rejected']
draft.refresh_from_db();values=set(draft.lines.values_list('quantity',flat=True));assert len(values)==1
assert q.summary(draft)['total'] in ('740.40','987.20')
def session(name,password):
    s=requests.Session();s.trust_env=False;url='http://127.0.0.1:8878'
    r=s.get(url+'/login/',timeout=30);token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',r.text)[1]
    r=s.post(url+'/login/',data={'username':name,'password':password,'csrfmiddlewaretoken':token},headers={'Referer':url+'/login/'},timeout=30)
    assert '/login/' not in r.url and r.status_code==200
    return s
def http_one(data):
    s=session(data[1],data[2]);measure=[];base='http://127.0.0.1:8878'
    for _ in range(5):
        t=time.monotonic();r=s.get(base+'/quotations/'+str(data[3])+'/',timeout=90);assert r.status_code==200;measure.append(time.monotonic()-t)
    r=s.get(base+'/quotations/'+str(data[3])+'/export/',timeout=90);assert r.status_code==200
    book=load_workbook(io.BytesIO(r.content));assert '工程报价书' in book.sheetnames;book.close()
    other=next(x for x in actors if x[0]!=data[0]);assert s.get(base+'/quotations/'+str(other[3])+'/',timeout=30).status_code==404
    s.close();return measure
with ThreadPoolExecutor(max_workers=4) as pool:http_latencies=[v for run in pool.map(http_one,actors) for v in run]
# Read actual historical records from the copied Registry using the existing
# copied owner. No credentials are logged or created in the real Registry.
rk=json.loads((ROOT/'runtime/registry/login-RK.json').read_text(encoding='utf-8'))
def historical_read(i):
    s=session(rk['username'],rk['password']);times=[]
    for keyword in ['吊顶','光电直读水表采集器','施耐德双电源开关']:
        t=time.monotonic();r=s.get('http://127.0.0.1:8878/prices/unified/',params={'q':keyword},timeout=120)
        assert r.status_code==200;times.append(time.monotonic()-t)
    s.close();return times
with ThreadPoolExecutor(max_workers=4) as pool:search_latencies=[v for run in pool.map(historical_read,range(4)) for v in run]
after={m.__name__:m.objects.count() for m in [PricePublication,ReviewDecision,SettlementDraft]};assert before==after
def stats(values):return {'requests':len(values),'p95_seconds':round(sorted(values)[max(0,int(len(values)*.95)-1)],3),'max_seconds':round(max(values),3)}
result={'scope':'isolated real Registry copy; simulated quotes; local HTTP only','concurrent_writers':4,'saved_lines':80,
    'write_seconds':round(write_seconds,3),'writes':stats(latencies),'quote_http':stats(http_latencies),
    'actual_history_search_http':stats(search_latencies),'export_count':4,'supplier_owner_isolation_passed':True,
    'simultaneous_stale_save':conflicts,'no_mixed_quantities_or_lost_update':True,
    'approvals_unchanged':before,'main_database_written':False,'external_model_called':False,'enterprise_load_certified':False}
(ROOT/'runtime/registry/operations-hardening/load-rehearsal.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result))

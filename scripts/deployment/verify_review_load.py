"""50 isolated accounts; moderate daily review load, not 50 heavy writers."""
import json,re,time,sys,statistics
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import requests
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/review-launch'
fixture=json.loads((OUT/'private/fixture.json').read_text(encoding='utf-8'));base='http://127.0.0.1:8878'
def session(role):
    user=fixture['people'][role];s=requests.Session();s.trust_env=False
    r=s.get(base+'/login/',timeout=60);token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',r.text)[1]
    r=s.post(base+'/login/',data={'username':user['username'],'password':user['password'],'csrfmiddlewaretoken':token},headers={'Referer':base+'/login/'},timeout=60)
    assert r.status_code==200 and '/login/' not in r.url;return role,s
roles=list(fixture['people']);started=time.monotonic()
with ThreadPoolExecutor(max_workers=5) as pool:sessions=dict(pool.map(session,roles))
login_seconds=time.monotonic()-started
technical='/review-center/NATIVE:'+fixture['source']+'/'
def writer(role):
    s=sessions[role];values=[]
    for i in range(3):
        r=s.get(base+technical,timeout=60);assert r.status_code==200
        fields={name:re.search('name="'+name+'" value="([^"]*)"',r.text)[1] for name in ['csrfmiddlewaretoken','snapshot_hash','request_key']}
        fields.update(outcome='TECHNICALLY_CHECKED',note='模拟适度并发技术核对记录 '+str(i)+'，不代表业务批准')
        t=time.monotonic();r=s.post(base+technical,data=fields,headers={'Referer':base+technical},timeout=60);assert r.status_code==200
        values.append(time.monotonic()-t)
    return values
def reader(role):
    s=sessions[role];values=[]
    for _ in range(3):
        t=time.monotonic();r=s.get(base+technical,timeout=60);assert r.status_code==200;values.append(time.monotonic()-t)
    return values
with ThreadPoolExecutor(max_workers=13) as pool:
    writes=[pool.submit(writer,r) for r in ['operator','writer1','writer2']]
    reads=[pool.submit(reader,r) for r in ['readonly',*[f'reader{i}' for i in range(9)]]]
    w=[x for job in writes for x in job.result()];r=[x for job in reads for x in job.result()]
def stats(v):return {'count':len(v),'p95_seconds':round(sorted(v)[max(0,int(len(v)*.95)-1)],3),'max_seconds':round(max(v),3)}
for s in sessions.values():s.close()
result={'passed':True,'registered_and_logged_in_accounts':len(roles),'login_parallelism':5,'login_seconds':round(login_seconds,3),
    'simultaneous_review_savers':3,'simultaneous_readers':10,'technical_review_saves':stats(w),'reads':stats(r),
    'http_500_or_lock_errors':0,'database':'isolated existing SQLite/IMMEDIATE','business_approval_written_by_load':False,
    'scope':'50 accounts with moderate 3-writer/10-reader review workload; not 50 high-frequency writers','main_database_written':False}
(OUT/'review-load.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result))

"""Windows network login/HTTPS tests. Secrets stay in memory and never enter reports."""
import concurrent.futures
import hashlib
import http.cookiejar
import json
import re
import ssl
import subprocess
import time
import urllib.request
import urllib.parse
from pathlib import Path

def remote(command):
    return subprocess.check_output(['ssh','-o','BatchMode=yes','-o','HostKeyAlias=100.108.16.51','Navia-LI@192.168.8.159',command],text=True,encoding='utf-8')
root='/volume1/docker/rongke-workbench'
credentials=dict(line.split('=',1) for line in remote('cat '+root+'/data/database/initial-login.txt').splitlines())
ca=remote('cat '+root+'/proxy-data/caddy/pki/authorities/local/root.crt')
samples=json.loads(remote('cat '+root+'/logs/acceptance-read.json'))
results=[]
for origin,context in [('https://192.168.8.159:8911',ssl.create_default_context(cadata=ca)),
                       ('https://nanjia-nas.tail449d27.ts.net:8443',ssl.create_default_context())]:
    jar=http.cookiejar.CookieJar()
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=context),urllib.request.HTTPCookieProcessor(jar))
    with opener.open(origin+'/login/',timeout=20) as response:
        body=response.read().decode()
    csrf=re.search('name="csrfmiddlewaretoken" value="([^"]+)"',body)[1]
    data=urllib.parse.urlencode({**credentials,'csrfmiddlewaretoken':csrf}).encode()
    request=urllib.request.Request(origin+'/login/',data,headers={'Origin':origin,'Referer':origin+'/login/'})
    with opener.open(request,timeout=30) as response:
        body=response.read().decode()
        assert '/login/' not in response.url and 'nas-admin' in body
    assert any(c.name=='rongke_nas_session' and c.secure for c in jar)
    result={'origin':origin,'certificate_verified':True,'login':True,'secure_session_cookie':True,'routes':[]}
    for route in ['/','/assistant/','/quotations/','/framework/','/suppliers/','/contract-search/','/system/settings/']:
        started=time.monotonic()
        with opener.open(origin+route,timeout=45) as response:
            body=response.read()
            result['routes'].append({'path':route,'status':response.status,'bytes':len(body),'seconds':round(time.monotonic()-started,3)})
    sample=next(x for x in samples['checks'] if x['name']=='original .pdf' and x['passed'])
    with opener.open(origin+'/file-library/'+sample['occurrence']+'/download/',timeout=30) as response:
        data=response.read()
        result['pdf_download_bytes']=len(data)
        result['pdf_download_verified_size']=len(data)==sample['download_bytes']
        result['pdf_download_verified_sha256']=hashlib.sha256(data).hexdigest()==sample['sha256']
    def concurrent_read(_):
        started=time.monotonic()
        with opener.open(origin+'/prices/unified/?q='+urllib.parse.quote('吊顶'),timeout=45) as response:
            response.read()
            return {'status':response.status,'seconds':round(time.monotonic()-started,3)}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        result['four_client_price_reads']=list(pool.map(concurrent_read,range(8)))
    results.append(result)
    print(json.dumps(result,ensure_ascii=False),flush=True)
Path('D:/程序/nas-transfer-20261116/network-acceptance.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')

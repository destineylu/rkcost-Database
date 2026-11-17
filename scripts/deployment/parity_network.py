"""Read-only ingress probes: a login/access gate is not business acceptance."""
import json
from pathlib import Path
import ssl
import subprocess
import urllib.error
import urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

checks=[]
opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
for url in ['https://192.168.8.159:8911/login/','https://nanjia-nas.tail449d27.ts.net:8443/login/','https://cost.ban-butterfly.top/login/']:
    try:
        try: response=opener.open(url,timeout=15)
        except urllib.error.HTTPError as error:response=error
        body=response.read(1024*1024).decode('utf-8','replace')
        checks.append({'url':url,'status':response.code,'location_host':urllib.parse.urlsplit(response.headers.get('Location','')).hostname,
            'login_form':('csrfmiddlewaretoken' in body and 'name="username"' in body),'tls_verified':True,
            'business_authenticated':False})
    except Exception as error:
        checks.append({'url':url,'error_type':type(error).__name__,'error':str(error)[:200],'business_authenticated':False})
    print(json.dumps(checks[-1]),flush=True)
result=subprocess.run(['curl.exe','--connect-timeout','10','--max-time','20','-sS','-o','NUL','-w','%{http_code} %{redirect_url}','https://cost.ban-butterfly.top/login/'],capture_output=True,text=True)
parts=result.stdout.strip().split(' ',1)
checks.append({'public_curl_returncode':result.returncode,'public_status':parts[0],
    'redirect_host':urllib.parse.urlsplit(parts[1]).hostname if len(parts)>1 else None,'business_authenticated':False})
out=Path(__file__).resolve().parents[2]/'docs/audit/evidence/network.json'
out.write_text(json.dumps(checks,indent=2))

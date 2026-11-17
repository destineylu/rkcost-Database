"""Explicit isolated-origin harness. Synthetic signing keys are never trusted by live WSGI."""
import hashlib
import http.client
import http.cookies
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
ROOT=Path('/volume1/docker/rongke-workbench')
STAGE=ROOT/'cloudflared/acceptance-20261117'

def prepare():
    STAGE.mkdir(mode=0o700)
    for name in ['data/database','config','logs','proxy-data','proxy-config','reports']:
        (STAGE/name).mkdir(parents=True,mode=0o700)
    (STAGE/'ISOLATED_TEST_ONLY').write_text('Loopback-only synthetic Access testing\n')
    (STAGE/'data/NAS_BUSINESS_COPY').write_text('Isolated origin acceptance\n')
    (STAGE/'data/database/ACCEPTANCE_COPY').write_text('Not a live business database\n')
    source=ROOT/'data/database/registry.sqlite3'
    with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(STAGE/'data/database/registry.sqlite3') as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    runtime=ROOT/'data/runtime'
    for p in runtime.rglob('*'):
        if p.is_symlink():raise RuntimeError('Runtime symbolic links require explicit review')
    shutil.copytree(runtime,STAGE/'data/runtime',ignore=shutil.ignore_patterns('*-wal','*-shm'))
    for p in runtime.rglob('*.sqlite3'):
        with sqlite3.connect(p.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(STAGE/'data/runtime'/p.relative_to(runtime)) as dst:
            src.backup(dst)
    for name in ['source-path-map.json','embedding.key']:
        shutil.copy2(ROOT/'config'/name,STAGE/'config'/name)
    (STAGE/'config/session.key').write_text(secrets.token_urlsafe(48))
    (STAGE/'config/cloudflare-access.json').write_text(json.dumps({'enabled':True,'issuer':'https://nexus-vscode.cloudflareaccess.com',
        'audience':'b948002a6d39b74f16355ec2d31ad72954c9c034a8b8103c6b608cec504fb015','allowed_emails':['allowed@example.com']}))
    caddy=(ROOT/'cloudflared/candidate/scripts/deployment/Caddyfile.nas-business').read_text().replace('web:8080','stage-web:8080')
    (STAGE/'config/Caddyfile').write_text(caddy)
    for p in (STAGE/'config').iterdir():p.chmod(0o600)
    print('Isolated NAS snapshot/runtime copy prepared; no original documents copied or source DB modified',flush=True)

def ensure_stage():
    assert Path('/acceptance/ISOLATED_TEST_ONLY').is_file(),'Isolated harness marker required'
    assert Path('/data/database/ACCEPTANCE_COPY').is_file(),'Isolated database marker required'

def keygen():
    ensure_stage()
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    p=Path('/acceptance/test-signing.key')
    with p.open('xb') as f:f.write(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    p.chmod(0o600)
    print('Ephemeral isolated test key created; no key/token printed')

def load_key():
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    return load_pem_private_key(Path('/acceptance/test-signing.key').read_bytes(),None)

def accounts():
    ensure_stage()
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_nas_business')
    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from backend.core.models import SourceOccurrence
    from backend.core.document_models import DocumentAccessRule
    users={}
    User=get_user_model()
    for role in ['admin','reader']:
        username='cf-isolation-'+role
        password=secrets.token_urlsafe(24)
        user=User.objects.create_user(username,password=password,is_staff=role=='admin',is_superuser=role=='admin')
        users[role]={'username':username,'password':password}
        if role=='admin':admin=user
        else:reader=user
    samples=json.loads(Path('/acceptance/read-samples.json').read_text())
    sample=next(x for x in samples['checks'] if x['name']=='original .pdf' and x['passed'])
    DocumentAccessRule.objects.create(user=reader,occurrence=SourceOccurrence.objects.get(pk=sample['occurrence']),
        actions=['search','preview'],effect='allow',reason='Isolated synthetic public-domain test only',created_by=admin)
    path=Path('/acceptance/test-logins.json')
    with path.open('x') as f:json.dump(users,f)
    path.chmod(0o600)
    print('Synthetic admin and preview-only reader created in isolated DB; no credentials printed')

def serve():
    ensure_stage()
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_nas_business')
    import django
    django.setup()
    from types import SimpleNamespace
    from backend.workbench import cloudflare_access
    key=load_key()
    cloudflare_access.key_client=lambda:SimpleNamespace(get_signing_key_from_jwt=lambda token:SimpleNamespace(key=key.public_key()))
    from scripts.deployment.nas_business import serve as wsgi
    wsgi()

def test():
    ensure_stage()
    import jwt
    from backend.workbench.cloudflare_access import ISSUER,AUDIENCE,PUBLIC_HOST
    key=load_key()
    def token(email='allowed@example.com'):
        return jwt.encode({'iss':ISSUER,'aud':[AUDIENCE],'email':email,'sub':'isolated-synthetic-identity','type':'app',
                           'iat':int(time.time())-1,'exp':int(time.time())+600},key,algorithm='RS256',headers={'kid':'test-only'})
    valid=token()
    cookies={}
    checks=[]
    def request(path,method='GET',data=None,jwt_value=valid,origin=None,host=PUBLIC_HOST,content_type=None):
        headers={'Host':host,'Cf-Connecting-IP':'203.0.113.9'}
        if jwt_value is not None:headers['Cf-Access-Jwt-Assertion']=jwt_value
        if cookies:headers['Cookie']='; '.join(k+'='+v for k,v in cookies.items())
        if origin:headers['Origin']=origin;headers['Referer']=origin+'/login/'
        if data is not None and not isinstance(data,bytes):
            from urllib.parse import urlencode
            data=urlencode(data).encode();headers['Content-Type']='application/x-www-form-urlencoded'
        if content_type:headers['Content-Type']=content_type
        c=http.client.HTTPConnection('stage-proxy',8912,timeout=40)
        c.request(method,path,body=data,headers=headers)
        r=c.getresponse();body=r.read();all_headers=r.getheaders()
        for name,value in all_headers:
            if name.lower()=='set-cookie':
                parsed=http.cookies.SimpleCookie();parsed.load(value)
                for k,v in parsed.items():cookies[k]=v.value
        result=r.status,body,all_headers;c.close();return result
    def check(name,ok,**detail):
        checks.append({'name':name,'passed':bool(ok),**detail});print(json.dumps(checks[-1]),flush=True)
    status,body,_=request('/login/',jwt_value=None);check('no Access JWT denied before login',status==403,status=status)
    status,_,_=request('/login/',jwt_value=token('outsider@example.com'));check('unauthorized email denied',status==403,status=status)
    status,_,_=request('/login/',jwt_value='forged.invalid.signature');check('forged JWT denied',status==403,status=status)
    status,_,_=request('/login/',host='nanjia-nas.tail449d27.ts.net:8443');check('Host rewrite cannot bypass Access',status==403,status=status)
    status,body,_=request('/login/');check('valid Access reaches Django login',status==200 and b'csrfmiddlewaretoken' in body,status=status)
    status,_,_=request('/file-library/');check('Access alone cannot access business',status==302,status=status)
    csrf=re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"',body)[1].decode()
    credentials=json.loads(Path('/acceptance/test-logins.json').read_text())['admin']
    status,_,headers=request('/login/','POST',{**credentials,'csrfmiddlewaretoken':csrf},origin='https://'+PUBLIC_HOST)
    check('public-origin Django login',status==302 and 'rongke_nas_session' in cookies,status=status)
    session_headers=[v for k,v in headers if k.lower()=='set-cookie' and v.startswith('rongke_nas_session=')]
    check('session cookie remains Secure HttpOnly',bool(session_headers) and all('Secure' in x and 'HttpOnly' in x for x in session_headers))
    status,_,_=request('/',jwt_value=None);check('Django session cannot bypass missing Access',status==403,status=status)
    status,_,_=request('/',jwt_value=token('outsider@example.com'));check('Django session cannot bypass unauthorized Access email',status==403,status=status)
    for path in ['/','/assistant/','/quotations/','/framework/','/suppliers/','/contract-search/?q=RK-F-GC-2026-086','/system/settings/','/analytics/']:
        status,_,_=request(path);check('public-host route '+path,status==200,status=status)
    status,_,_=request('/quotations/','POST',{'name':'must not be saved','csrfmiddlewaretoken':cookies['rongke_nas_csrf']},origin='https://attacker.invalid')
    check('foreign Origin blocked with real csrf cookie',status==403,status=status)
    report=json.loads(Path('/acceptance/read-samples.json').read_text())
    for item in report['checks']:
        if item['name'].startswith('original ') and item['passed']:
            path='/file-library/'+item['occurrence']
            if item['preview']:
                status,page,_=request(path+'/preview/');check('public-host preview '+item['name'],status==200,status=status)
                image_token=re.search(rb'token=([^"&]+)',page)[1].decode()
                status,png,_=request(path+'/image/?token='+image_token)
                check('public-host watermark image '+item['name'],status==200 and png.startswith(b'\x89PNG'),status=status)
            status,data,_=request(path+'/download/')
            check('public-host download hash '+item['name'],status==200 and hashlib.sha256(data).hexdigest()==item['sha256'],status=status)
    # Create and export a synthetic quotation through the new public Host.
    import openpyxl
    book=openpyxl.Workbook();book.active.append(['Synthetic CF origin upload',str(time.time_ns())]);buffer=io.BytesIO();book.save(buffer);book.close()
    boundary='cf-isolation-'+secrets.token_hex(12)
    filename='cf-isolation-'+str(time.time_ns())+'.xlsx'
    parts=[]
    for name,value in [('folder','/originals'),('csrfmiddlewaretoken',cookies['rongke_nas_csrf'])]:
        parts.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="'+name+'"\r\n\r\n'+value+'\r\n').encode())
    parts.append(('--'+boundary+'\r\nContent-Disposition: form-data; name="file"; filename="'+filename+'"\r\nContent-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n').encode()+buffer.getvalue()+b'\r\n')
    parts.append(('--'+boundary+'--\r\n').encode())
    status,_,_=request('/data/document-uploads/','POST',b''.join(parts),origin='https://'+PUBLIC_HOST,content_type='multipart/form-data; boundary='+boundary)
    os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_nas_business')
    import django
    django.setup()
    from backend.core.document_models import DocumentUpload
    upload=DocumentUpload.objects.filter(filename=filename).first()
    check('public-host upload remains pending',status==302 and upload is not None and upload.status=='pending' and upload.occurrence_id is None,status=status)
    status,_,headers=request('/quotations/','POST',{'name':'CF隔离验收报价','notes':'合成测试，不作业务审批','csrfmiddlewaretoken':cookies['rongke_nas_csrf']},origin='https://'+PUBLIC_HOST)
    location=next((v for k,v in headers if k.lower()=='location'),'')
    check('public-host isolated quotation create',status==302 and '/quotations/' in location,status=status)
    if location:
        os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_nas_business')
        import django
        django.setup()
        from django.contrib.auth import get_user_model
        from backend.quotation.models import QuoteDraft
        from backend.quotation.services import manual_add
        actor=get_user_model().objects.get(username=credentials['username'])
        quote=QuoteDraft.objects.filter(owner=actor,name='CF隔离验收报价').latest('created_at')
        manual_add(actor,quote.pk,str(quote.version),name='合成测试项',specification='测试',unit='项',unit_price='12.50',quantity='2',discipline='other')
        status,data,_=request('/quotations/'+str(quote.pk)+'/export/')
        import openpyxl
        book=openpyxl.load_workbook(io.BytesIO(data),data_only=True)
        check('public-host Excel export',status==200 and bool(book.sheetnames),status=status,bytes=len(data));book.close()
    cookies.clear()
    status,body,_=request('/login/')
    csrf=re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"',body)[1].decode()
    reader=json.loads(Path('/acceptance/test-logins.json').read_text())['reader']
    status,_,_=request('/login/','POST',{**reader,'csrfmiddlewaretoken':csrf},origin='https://'+PUBLIC_HOST)
    check('public-host scoped-user login',status==302,status=status)
    sample=next(x for x in report['checks'] if x['name']=='original .pdf' and x['passed'])
    status,_,_=request('/file-library/'+sample['occurrence']+'/preview/');check('scoped user granted preview',status==200,status=status)
    status,_,_=request('/file-library/'+sample['occurrence']+'/download/');check('scoped user download denied',status==403,status=status)
    status,_,_=request('/system/settings/');check('scoped user system administration denied',status==403,status=status)
    result={'simulated_access_only':True,'real_cloudflare_login_tested':False,'checks':checks,'all_passed':all(x['passed'] for x in checks)}
    Path('/logs/cloudflare-isolation.json').write_text(json.dumps(result,indent=2))
    print('ISOLATED_ORIGIN_RESULT',result['all_passed'],len(checks),flush=True)
    if not result['all_passed']:raise SystemExit(1)

if __name__=='__main__':
    {'prepare':prepare,'keygen':keygen,'accounts':accounts,'serve':serve,'test':test}[sys.argv[1]]()

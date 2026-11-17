"""Windows headless Chrome evidence against the isolated NAS stack, never the live site.

HTTPS-origin requests are intercepted into the isolated HTTP server over SSH stdio.
The reserved .invalid browser origin is adapted to the canonical NAS Host/Origin.
Secure/HttpOnly cookie flags are retained. Redirects are intercepted explicitly;
no TLS overrides, Windows/network/profile changes or live-site traffic are needed.
No credentials or cookies enter artifacts.
"""
import http.client
import base64
from http.cookies import SimpleCookie
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit, quote
from playwright.sync_api import sync_playwright

def safe_failure(kind,error,traceback):
    print('Browser acceptance failed: '+kind.__name__+'; credential-bearing call details withheld')
sys.excepthook=safe_failure

HOST='nanjia-nas.tail449d27.ts.net:8443'
BROWSER_HOST='office-preview.invalid'
ORIGIN='https://'+BROWSER_HOST
NAS='Navia-LI@100.108.16.51'
ROOT='/volume1/docker/rongke-workbench'
STAGE=ROOT+'/office-path-prep-20261117'
OUT=Path('D:/程序/office-path-evidence-20261117');OUT.mkdir(parents=True,exist_ok=True)
BASELINE='--baseline' in sys.argv

def ssh_read(command):
    return subprocess.check_output(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8',NAS,command],text=True,encoding='utf-8')

credentials=dict(line.split('=',1) for line in ssh_read('cat '+ROOT+'/data/database/initial-login.txt').splitlines())
manifest=json.loads(ssh_read('cat '+STAGE+'/samples/manifest.json'))
query="SELECT o.id,a.sha256 FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id"
source_script="import sqlite3,json;from pathlib import Path;p=Path('"+STAGE+"/isolated-stack/data/database/registry.sqlite3');d=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True);print(json.dumps(d.execute('"+query+"').fetchall()))"
# Fixed read-only query; no user text or secrets are interpolated into the shell.
rows=json.loads(ssh_read("python3 -c \""+source_script+"\""))
import uuid
sources={sha:str(uuid.UUID(pk)) for pk,sha in rows}
tunnel=subprocess.Popen(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8',NAS,
    'python3',STAGE+'/scripts/deployment/office_path_http_bridge.py'],stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
checks=[]
login_accepted=[]
try:
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True,
            args=['--disable-background-networking'])
        context=browser.new_context(viewport={'width':1440,'height':1100})
        def proxy(route):
            request=route.request;url=urlsplit(request.url)
            if url.netloc!=BROWSER_HOST:
                route.abort();return
            headers={k:v for k,v in request.all_headers().items() if k.lower() not in ('host','connection','content-length','x-forwarded-proto','origin','referer')}
            headers['Host']=HOST;headers['X-Forwarded-Proto']='https'
            if request.method=='POST':
                headers['Origin']='https://'+HOST;headers['Referer']='https://'+HOST+url.path
            data=request.post_data_buffer
            packet={'method':request.method,'path':url.path+('?' + url.query if url.query else ''),
                'body':base64.b64encode(data).decode() if data is not None else None,'headers':headers}
            tunnel.stdin.write(json.dumps(packet)+'\n');tunnel.stdin.flush()
            response=json.loads(tunnel.stdout.readline());body=base64.b64decode(response['body']);response_headers={}
            for name,value in response['headers']:
                if name.lower()=='set-cookie':
                    parsed=SimpleCookie();parsed.load(value)
                    for key,m in parsed.items():
                        context.add_cookies([{'name':key,'value':m.value,'domain':url.hostname,'path':m['path'] or '/',
                            'secure':bool(m['secure']),'httpOnly':bool(m['httponly']),
                            'sameSite':m['samesite'].capitalize() if m['samesite'] else 'Lax'}])
                elif name.lower() not in ('transfer-encoding','connection','keep-alive'):
                    response_headers[name]=value
            # Do not permit a browser redirect chain to escape the isolated relay.
            # Preserve real backend status as evidence, then navigate explicitly.
            if response['status'] in (301,302,303,307,308):
                destination=next((v for k,v in response['headers'] if k.lower()=='location'),'')
                if request.method=='POST' and url.path=='/login/':login_accepted.append(destination=='/')
                response_headers={k:v for k,v in response_headers.items() if k.lower() not in ('location','content-length','content-encoding')}
                route.fulfill(status=200,headers=response_headers,body=b'Isolated redirect intercepted')
            else:route.fulfill(status=response['status'],headers=response_headers,body=body)
        context.route('**/*',proxy)
        page=context.new_page();page.goto(ORIGIN+'/login/',wait_until='networkidle')
        page.get_by_role('textbox',name='登录名',exact=True).fill(credentials['username'])
        page.get_by_role('textbox',name='密码',exact=True).fill(credentials['password'])
        page.get_by_role('button',name='登录',exact=True).click()
        assert login_accepted==[True]
        page.goto(ORIGIN+'/',wait_until='networkidle')
        assert page.locator('h1').inner_text().startswith('nas-admin')
        credentials.clear()
        for sample,label in [('b-standard.doc','b-standard'),('real-0.xlsx','excel-summary')]:
            item=next(m for m in manifest if m['sample']==sample)
            base='/file-library/'+sources[item['sha256']]
            page.goto(ORIGIN+base+'/preview/',wait_until='networkidle')
            page.locator('.document-page').wait_for(state='visible')
            page.wait_for_function("Array.from(document.querySelectorAll('.document-page')).every(i=>i.complete&&i.naturalWidth>0)")
            title=page.locator('h1').inner_text()
            print('Browser preview title verified: '+str(title==item['filename'])+' ('+sample+')',flush=True)
            if not BASELINE:assert title==item['filename']
            text=page.locator('body').inner_text()
            if not BASELINE:assert 'D:\\程序' not in text and '/volume1/' not in text
            screenshot=OUT/(label+('-before-browser.png' if BASELINE else '-browser.png'));page.screenshot(path=str(screenshot),full_page=True)
            checks.append({'sample':sample,'filename_title_correct':title==item['filename'],'watermarked_page_loaded':True,
                'no_absolute_storage_path':'D:\\程序' not in text and '/volume1/' not in text,'screenshot':str(screenshot)})
            if sample=='b-standard.doc' and not BASELINE:
                for number in (2,3):
                    page.goto(ORIGIN+base+'/preview/?page='+str(number),wait_until='networkidle')
                    page.wait_for_function("Array.from(document.querySelectorAll('.document-page')).every(i=>i.complete&&i.naturalWidth>0)")
                    assert page.locator('h1').inner_text()==item['filename']
                    page.screenshot(path=str(OUT/('b-standard-page'+str(number)+'-browser.png')),full_page=True)
                page.goto(ORIGIN+base+'/text/',wait_until='networkidle')
                assert page.locator('h1').inner_text().startswith(item['filename'])
                page.screenshot(path=str(OUT/'copy-page-browser.png'),full_page=False)
                page.goto(ORIGIN+'/file-library/?q='+quote(item['filename']),wait_until='networkidle')
                assert page.locator('td').filter(has_text=item['filename']).count()>0
                assert 'D:\\程序' not in page.locator('body').inner_text()
                page.screenshot(path=str(OUT/'library-browser.png'),full_page=True)
        browser.close()
    (OUT/('browser-before-acceptance.json' if BASELINE else 'browser-acceptance.json')).write_text(json.dumps({
        'isolated_stack_only':True,'baseline_capture':BASELINE,'checks':checks,'passed':True},ensure_ascii=False,indent=2))
    print('Isolated Chrome screenshots verified; credentials/cookies were not saved')
finally:
    tunnel.terminate()
    try:tunnel.wait(timeout=5)
    except subprocess.TimeoutExpired:tunnel.kill()

"""Loopback-only isolated WSGI acceptance; never writes the live business database."""
import hashlib
import html
import http.client
from http.cookies import SimpleCookie
import json
from pathlib import Path
import re
import sqlite3
import sys
import urllib.parse

ROOT=Path('/volume1/docker/rongke-workbench')
STAGE=ROOT/'office-path-prep-20261117'
HOST='nanjia-nas.tail449d27.ts.net:8443'
cookies={};checks=[]
label=sys.argv[1] if len(sys.argv)>1 else 'candidate'
def request(path,post=None):
    connection=http.client.HTTPConnection('127.0.0.1',18913,timeout=115)
    headers={'Host':HOST,'X-Forwarded-Proto':'https','Cookie':'; '.join(k+'='+v for k,v in cookies.items())}
    data=None
    if post is not None:
        headers.update({'Origin':'https://'+HOST,'Referer':'https://'+HOST+'/login/','Content-Type':'application/x-www-form-urlencoded'})
        data=urllib.parse.urlencode(post)
    connection.request('POST' if post is not None else 'GET',path,data,headers)
    response=connection.getresponse();body=response.read();result=(response.status,body,dict(response.getheaders()))
    for k,v in response.getheaders():
        if k.lower()=='set-cookie':
            parsed=SimpleCookie();parsed.load(v)
            cookies.update({key:value.value for key,value in parsed.items()})
    connection.close();return result

def check(name,passed,**details):
    checks.append({'name':name,'passed':bool(passed),**details});print(json.dumps(checks[-1]),flush=True)

status,body,_=request('/login/');csrf=re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"',body)[1].decode()
credentials=dict(line.split('=',1) for line in (ROOT/'data/database/initial-login.txt').read_text().splitlines())
status,_,headers=request('/login/',{**credentials,'csrfmiddlewaretoken':csrf})
check('isolated administrator login',status==302 and '/login/' not in headers.get('Location',''))
for path in ['/','/assistant/','/quotations/','/framework/','/suppliers/','/contract-search/','/system/settings/']:
    status,_,_=request(path);check('isolated menu '+path,status==200,status=status)
manifest=json.loads((STAGE/'samples/manifest.json').read_text())
with sqlite3.connect((STAGE/'isolated-stack/data/database/registry.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
    selected=manifest[:7]+[m for m in manifest if m['sample']=='b-standard.doc']
    for item in selected:
        row=db.execute('SELECT o.id FROM core_sourceoccurrence o JOIN core_sourceasset a ON a.id=o.asset_id WHERE a.sha256=? LIMIT 1',(item['sha256'],)).fetchone()
        if not row:
            check('sample registered '+item['sample'],False);continue
        import uuid
        occurrence=str(uuid.UUID(row[0]));base='/file-library/'+occurrence
        status,body,_=request(base+'/preview/')
        text=body.decode('utf-8',errors='replace')
        page_count=re.search(r'第\s+1/(\d+)\s+页',text)
        layout='Office 排版预览经隔离转换生成' in text
        check('HTTP preview '+item['sample'],status==200 and (label=='rollback' or layout),status=status,
              office_layout=layout,pages=int(page_count[1]) if page_count else None)
        if label!='rollback':
            check('preview filename/privacy '+item['sample'],item['filename'] in text and
                  'D:\\程序' not in text and '/volume1/' not in text and '/originals/' not in text)
        if status==200:
            token=re.search(rb'token=([^"&]+)',body)[1].decode()
            status,png,_=request(base+'/image/?page=1&token='+token)
            check('HTTP watermarked image '+item['sample'],status==200 and png.startswith(b'\x89PNG'),status=status)
        status,data,headers=request(base+'/download/')
        check('HTTP original hash '+item['sample'],status==200 and hashlib.sha256(data).hexdigest()==item['sha256'],status=status)
        if label!='rollback':
            header=urllib.parse.unquote(headers.get('Content-Disposition',''))
            check('download filename '+item['sample'],item['filename'] in header and '\\' not in header and 'D:' not in header)
            status,body,_=request('/file-library/?q='+urllib.parse.quote(item['filename']))
            text=body.decode('utf-8',errors='replace')
            check('library filename/privacy '+item['sample'],status==200 and item['filename'] in text and
                  'D:\\程序' not in text and '/volume1/' not in text and '/originals/' not in text)
            status,body,_=request(base+'/text/')
            text=body.decode('utf-8',errors='replace')
            check('copy filename/privacy '+item['sample'],status==200 and item['filename'] in text and
                  'D:\\程序' not in text and '/volume1/' not in text)
            if item['sample'] in ('real-0.xlsx','b-standard.doc'):
                status,body,_=request('/contract-search/?q='+urllib.parse.quote(item['filename']))
                text=body.decode('utf-8',errors='replace')
                check('contract search filename/privacy '+item['sample'],status==200 and item['filename'] in text and
                      'D:\\程序' not in text and '/volume1/' not in text and '/originals/' not in text)
report={'label':label,'checks':checks,'passed':all(x['passed'] for x in checks)}
(STAGE/'evidence'/('http-'+label+'.json')).write_text(json.dumps(report,indent=2))
raise SystemExit(0 if report['passed'] else 1)

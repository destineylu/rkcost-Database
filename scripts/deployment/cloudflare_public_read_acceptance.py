"""Read-only public acceptance using locally protected, temporary browser cookies.

No credentials, cookies, JWTs or document contents are written to the report.
"""
import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ORIGIN = 'https://cost.ban-butterfly.top'
private = Path(os.environ['TEMP']) / 'rongke-external-acceptance'
cookies = json.loads((private / 'cookies.json').read_text())['cookies']
cookie_header = '; '.join(c['name'] + '=' + c['value'] for c in cookies)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
checks = []

def request(path, cookie=cookie_header, data=None, extra=None):
    headers = {'Cookie': cookie, 'User-Agent': 'curl/8.16.0', **(extra or {})}
    try:
        response = opener.open(urllib.request.Request(ORIGIN + path, data=data, headers=headers), timeout=60)
    except urllib.error.HTTPError as error:
        response = error
    return response.status, response.read(), response.headers, response.url

def check(name, passed, **details):
    checks.append({'name': name, 'passed': bool(passed), **details})
    print(json.dumps(checks[-1]), flush=True)

for path in ['/', '/assistant/', '/quotations/', '/framework/', '/suppliers/',
             '/contract-search/?q=RK-F-GC-2026-086', '/system/settings/', '/analytics/',
             '/prices/unified/?q=%E5%90%8A%E9%A1%B6']:
    status, body, _, final_url = request(path)
    check('public route ' + path, status == 200 and 'cloudflareaccess.com' not in final_url
          and b'nas-admin' in body, status=status)

samples = json.loads(subprocess.check_output(['ssh', '-o', 'BatchMode=yes',
    'Navia-LI@100.108.16.51',
    'cat /volume1/docker/rongke-workbench/logs/acceptance-read.json'], text=True, encoding='utf-8'))
for item in samples['checks']:
    if not item['name'].startswith('original ') or not item['passed']:
        continue
    path = '/file-library/' + item['occurrence']
    if item['preview']:
        status, body, _, _ = request(path + '/preview/')
        check('preview ' + item['name'], status == 200, status=status)
        match = re.search(rb'token=([^"&]+)', body)
        if match:
            status, png, _, _ = request(path + '/image/?token=' + match[1].decode())
            check('watermarked image ' + item['name'], status == 200 and png.startswith(b'\x89PNG'), status=status)
    status, data, _, _ = request(path + '/download/')
    check('download SHA256 ' + item['name'], status == 200 and
          hashlib.sha256(data).hexdigest() == item['sha256'], status=status, bytes=len(data))

access_only = '; '.join(c['name'] + '=' + c['value'] for c in cookies if c['name'] == 'CF_Authorization')
status, body, _, final_url = request('/contract-search/', cookie=access_only)
check('Access identity requires separate Django login', status == 200 and '/login/' in final_url
      and '账号登录' in body.decode('utf-8', errors='replace'), status=status)
session = next(c for c in cookies if c['name'] == 'rongke_nas_session')
check('Django session Secure and HttpOnly', session['secure'] and session['httpOnly'])
report = {'checked_at': datetime.now(timezone.utc).isoformat(), 'origin': ORIGIN,
          'real_access_and_admin_login': True, 'read_only_business_tests': True,
          'checks': checks, 'passed': all(c['passed'] for c in checks)}
Path('D:/程序/cloudflare-cost-public-read-20261117.json').write_text(json.dumps(report, indent=2))
raise SystemExit(0 if report['passed'] else 1)

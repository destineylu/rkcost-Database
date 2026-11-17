"""Public reader tests; requires separately approved temporary NAS test account."""
import http.cookiejar
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

origin = 'https://cost.ban-butterfly.top'
private = Path(os.environ['TEMP']) / 'rongke-external-acceptance'
credentials = json.loads((private / 'reader.json').read_text())
cookies = json.loads((private / 'cookies.json').read_text())['cookies']
jar = http.cookiejar.CookieJar()
for c in cookies:
    if c['name'] == 'CF_Authorization':
        jar.set_cookie(http.cookiejar.Cookie(0, c['name'], c['value'], None, False,
            'cost.ban-butterfly.top', False, False, '/', True, True, None, True, None, None, {}))
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar))

def request(path, data=None):
    headers = {'User-Agent': 'curl/8.16.0', 'Origin': origin, 'Referer': origin + '/login/'}
    try:
        r = opener.open(urllib.request.Request(origin + path, data=data, headers=headers), timeout=45)
    except urllib.error.HTTPError as e:
        r = e
    return r.status, r.read(), r.url

status, body, _ = request('/login/')
csrf = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', body)[1].decode()
status, body, final_url = request('/login/', urllib.parse.urlencode({
    'username': credentials['username'], 'password': credentials['password'],
    'csrfmiddlewaretoken': csrf}).encode())
checks = [{'name': 'ordinary user real public login', 'passed': status == 200 and '/login/' not in final_url}]
for path, expected, name in [
    ('/file-library/' + credentials['occurrence'] + '/preview/', 200, 'granted PDF preview'),
    ('/file-library/' + credentials['occurrence'] + '/download/', 403, 'original download denied'),
    ('/system/settings/', 403, 'system administration denied')]:
    status, _, _ = request(path)
    checks.append({'name': name, 'passed': status == expected, 'status': status})
result = {'origin': origin, 'temporary_account': credentials['username'], 'checks': checks,
          'passed': all(x['passed'] for x in checks)}
Path('D:/程序/cloudflare-cost-public-reader-20261117.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
raise SystemExit(0 if result['passed'] else 1)

"""Run with the project Python plus Playwright. Starts only an isolated TLS loopback."""
import argparse
import datetime
import io
import json
import re
import ssl
import tempfile
import threading
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIRequestHandler, make_server
from unittest.mock import patch

import django
from django.conf import settings
from django.core.management import call_command
from django.core.wsgi import get_wsgi_application
from django.middleware.csrf import _does_token_match
from django.test import override_settings
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from playwright.sync_api import sync_playwright

django.setup()
from django.contrib.auth import get_user_model
from tests.workbench.test_public_login_csrf import STRICT_MIDDLEWARE, COOKIE
from tests.workbench.test_cloudflare_access import CloudflareAccessTests
from backend.workbench import cloudflare_access as access


class Quiet(WSGIRequestHandler):
    def log_message(self, *_):
        pass


def run(legacy_strict=False, administrator=False):
    records = []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        # Isolate the database before opening the first Django connection.
        settings.DATABASES['default']['NAME'] = str(root / 'browser.sqlite3')
        call_command('migrate', verbosity=0, interactive=False)
        user = get_user_model().objects.create_user('browser-fixture', password='fixture-secret-only',
                                                   is_superuser=administrator, is_staff=administrator)
        f = CloudflareAccessTests()
        f.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        f.setUp()
        f.path.write_text(json.dumps({**f.config, 'email_policy':'access_application'}))
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(f.key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(days=1))
                .not_valid_after(now+datetime.timedelta(days=1)).add_extension(
                    x509.SubjectAlternativeName([x509.DNSName('localhost')]), critical=False).sign(f.key, hashes.SHA256()))
        (root/'cert.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        (root/'key.pem').write_bytes(f.key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(root/'cert.pem',root/'key.pem')
        received = []
        try:
            with patch.object(access, 'PUBLIC_HOST','localhost'), override_settings(
                ALLOWED_HOSTS=['localhost', '127.0.0.1'], MIDDLEWARE=STRICT_MIDDLEWARE, CSRF_COOKIE_NAME=COOKIE,
                SESSION_COOKIE_SAMESITE='Strict' if legacy_strict else 'Lax',
                CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SECURE=True, WORKBENCH_REFERRER_POLICY='same-origin',
                CSRF_FAILURE_VIEW='backend.workbench.account_views.csrf_failure'):
                app = get_wsgi_application()
                def edge(env, start):
                    path = env['PATH_INFO']
                    jar = SimpleCookie(env.get('HTTP_COOKIE',''))
                    env['wsgi.url_scheme'] = 'https'
                    site = 'https://' + env['HTTP_HOST'].replace('127.0.0.1', 'localhost')
                    if path == '/__fixture_access/other-site':
                        target = site + '/__fixture_access/callback'
                        start('200 OK', [('Content-Type', 'text/html')])
                        return [f'<a href="{target}">Return to workbench</a>'.encode()]
                    if path == '/__fixture_access/callback':
                        token = f.token({'email':'newly-added@example.com', 'sub':'newly-added'})
                        start('302 Found', [('Location', site+'/quotations/'),
                            ('Set-Cookie', f'CF_Authorization={token}; Secure; HttpOnly; Path=/; SameSite=None')])
                        return [b'']
                    if path.startswith('/__fixture_access/'):
                        subject = 'other' if path.endswith('/switch') else 'newly-added'
                        token = f.token({'email':subject+'@example.com','sub':subject,
                                         'nonce':len(records)})
                        start('302 Found',[('Location','/login/'),('Set-Cookie',f'CF_Authorization={token}; Secure; HttpOnly; Path=/; SameSite=Lax')])
                        return [b'']
                    if 'CF_Authorization' not in jar:
                        start('302 Found',[('Location','/__fixture_access/start')])
                        return [b'']
                    env['HTTP_CF_ACCESS_JWT_ASSERTION'] = jar['CF_Authorization'].value
                    if path == '/login/' and env['REQUEST_METHOD']=='POST':
                        raw = env['wsgi.input'].read(int(env['CONTENT_LENGTH']))
                        env['wsgi.input'] = io.BytesIO(raw)
                        submitted = parse_qs(raw.decode()).get('csrfmiddlewaretoken',[''])[0]
                        received.append({'cookie_returned':COOKIE in jar,
                            'token_matches': bool(COOKIE in jar and submitted and _does_token_match(submitted,jar[COOKIE].value))})
                    def record_status(status, headers, exc_info=None):
                        if path in ('/quotations/', '/login/'):
                            records.append({'event':'app-navigation', 'path':path,
                                'status':int(status.split()[0]),
                                'access_present':'CF_Authorization' in jar,
                                'session_present':settings.SESSION_COOKIE_NAME in jar})
                        return start(status, headers, exc_info)
                    return app(env,record_status)

                with make_server('127.0.0.1',0,edge,handler_class=Quiet) as server:
                    server.socket=tls.wrap_socket(server.socket,server_side=True)
                    threading.Thread(target=server.serve_forever,daemon=True).start()
                    origin=f'https://localhost:{server.server_port}'
                    try:
                        with sync_playwright() as pw:
                            browser=pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe')
                            ctx=browser.new_context(ignore_https_errors=True)
                            a,b=ctx.new_page(),ctx.new_page()
                            def ck():
                                return next(c for c in ctx.cookies([origin]) if c['name']==COOKIE)
                            def token(page):
                                return page.locator('input[name=csrfmiddlewaretoken]').input_value()
                            def report(name,passed):
                                records.append({'check':name,'passed':bool(passed)})
                                assert passed,name
                            a.goto(origin+'/login/')
                            first=ck()
                            report('simulated Access callback issues secure app cookie',first['secure'] and _does_token_match(token(a),first['value']))
                            b.goto(origin+'/login/')
                            report('two tabs have different masks for one cookie',token(a)!=token(b) and _does_token_match(token(b),first['value']))
                            c=ctx.new_page()
                            c.goto(origin+'/__fixture_access/refresh')
                            report('same Access identity reauthentication preserves CSRF cookie',ck()['value']==first['value'])
                            for page in (a,b):
                                page.fill('#id_username',user.username)
                                page.fill('#id_password','fixture-secret-only')
                            a.get_by_role('button',name='登录',exact=True).click()
                            report('browser automatically returned matching cookie and POST token',received[-1]=={'cookie_returned':True,'token_matches':True})
                            report('Django login rotated CSRF cookie',ck()['value']!=first['value'])
                            b.get_by_role('button',name='登录',exact=True).click()
                            report('old tab rejected with recovery link',received[-1]=={'cookie_returned':True,'token_matches':False} and b.get_by_text('重新打开登录页',exact=True).count()==1)
                            c.goto(origin.replace('localhost', '127.0.0.1')+'/__fixture_access/other-site')
                            started = len(records)
                            c.get_by_role('link', name='Return to workbench').click()
                            c.wait_for_load_state('load')
                            quote = next(r for r in records[started:] if r.get('path')=='/quotations/')
                            report('cross-site callback session cookie expected',
                                   quote['access_present'] and quote['session_present'] == (not legacy_strict))
                            if legacy_strict:
                                report('legacy browser issues a Django login redirect', quote['status']==302)
                            else:
                                c.wait_for_url('**/quotations/')
                                report('same Access identity returns directly to requested menu', quote['status']==200)
                                if not administrator:
                                    for path in ('/suppliers/', '/system/settings/'):
                                        report('business permission still denied '+path,c.goto(origin+path).status==403)
                                        report('valid session retained after 403 '+path,c.goto(origin+'/quotations/').status==200)
                            # Start a same-site chain to test a genuine identity change independently.
                            a.goto(origin+'/quotations/')
                            a.goto(origin+'/__fixture_access/switch')
                            a.locator('#id_username').wait_for(state='visible',timeout=5000)
                            report('different Access identity receives a fresh Django login form',
                                   records[-2]['status']==302 and records[-1]['status']==200
                                   and not records[-1]['session_present'])
                            a.fill('#id_username',user.username)
                            a.fill('#id_password','fixture-secret-only')
                            received_count = len(received)
                            a.get_by_role('button',name='登录',exact=True).click()
                            report('fresh form after identity change submits with matching CSRF',
                                   len(received)==received_count+1
                                   and received[-1]=={'cookie_returned':True,'token_matches':True}
                                   and records[-1]['status']==302)
                            browser.close()
                    finally:
                        server.shutdown()
        except Exception:
            print(json.dumps({'checks':records},ensure_ascii=False))
            raise
        finally:
            from django.db import connections
            connections.close_all()
            f.doCleanups()
    print(json.dumps({'isolated_chrome':True,'actual_cloudflare_identity_provider':False,'checks':records},ensure_ascii=False))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--legacy-strict', action='store_true')
    parser.add_argument('--administrator', action='store_true')
    args = parser.parse_args()
    run(args.legacy_strict, args.administrator)

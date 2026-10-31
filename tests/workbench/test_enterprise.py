import copy,ipaddress,json,tempfile,secrets
from pathlib import Path
from unittest.mock import patch
from django.test import SimpleTestCase,TestCase,RequestFactory,override_settings
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from backend.operations.enterprise import validate_config,ROOT
from backend.operations.enterprise_middleware import EnterpriseBoundary


class EnterpriseConfigTests(SimpleTestCase):
    def setUp(self):
        (ROOT/'tmp/enterprise-rehearsal').mkdir(parents=True,exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=ROOT/'tmp/enterprise-rehearsal');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'registry.sqlite3').touch()
        (self.root/'ISOLATED_REHEARSAL_ONLY.json').write_text('{"simulated":true}')
        for name in ['secret','proxy','password']:(self.root/name).write_text(secrets.token_urlsafe(48))
        self.raw={'mode':'rehearsal','public_origin':'https://127.0.0.1:8943','client_networks':['127.0.0.0/8'],
            'runtime_root':str(self.root),'secret_key_file':'secret','proxy_token_file':'proxy',
            'database':{'engine':'sqlite3','path':str(self.root/'registry.sqlite3')}}
    def check(self,raw=None):return validate_config(raw or self.raw,self.root)
    def test_isolated_profile_keeps_sqlite_and_exact_https_host(self):
        result=self.check();self.assertEqual(result['database']['ENGINE'],'django.db.backends.sqlite3');self.assertEqual(result['host'],'127.0.0.1')
    def test_no_http_wildcard_placeholder_or_unrestricted_network(self):
        for origin in ['http://127.0.0.1','https://*.example.org','https://REQUIRED.invalid','https://127.0.0.1:bad']:
            raw=copy.deepcopy(self.raw);raw['public_origin']=origin
            with self.assertRaises(ImproperlyConfigured):self.check(raw)
        self.raw['client_networks']=['0.0.0.0/0']
        with self.assertRaises(ImproperlyConfigured):self.check()
    def test_rehearsal_cannot_point_at_original_registry(self):
        self.raw['runtime_root']=str(ROOT/'runtime/registry')
        with self.assertRaises(ImproperlyConfigured):self.check()
    def test_rehearsal_cannot_use_main_database_or_force_postgres(self):
        self.raw['database']['path']=str(ROOT/'runtime/registry/registry.sqlite3')
        with self.assertRaises(ImproperlyConfigured):self.check()
        self.raw['database']['path']=str(self.root/'registry.sqlite3');self.raw['database']['engine']='postgresql'
        with self.assertRaises(ImproperlyConfigured):self.check()
    def test_proxy_secret_outside_private_directory_rejected(self):
        self.raw['proxy_token_file']='../outside'
        with self.assertRaises(ImproperlyConfigured):self.check()
    def test_production_refuses_real_untransitioned_RK(self):
        self.raw.update(mode='production',runtime_root=str(ROOT/'runtime/registry'),public_origin='https://cost.corp.internal')
        self.raw['database']['path']=str(ROOT/'runtime/registry/registry.sqlite3')
        with patch('pathlib.Path.read_text',autospec=True,side_effect=lambda p,**kw:'{"phase":"development"}' if p.name=='rk-access-lifecycle.json' else 'x'*64):
            with self.assertRaisesRegex(ImproperlyConfigured,'transition incomplete'):self.check()


@override_settings(ENTERPRISE_PROXY_TOKEN='a'*64,ENTERPRISE_CLIENT_NETWORKS=['10.20.0.0/16'])
class EnterpriseBoundaryTests(SimpleTestCase):
    def request(self,**extra):
        args={'REMOTE_ADDR':'127.0.0.1','HTTP_X_RONGKE_PROXY_TOKEN':'a'*64,'HTTP_X_RONGKE_HTTPS':'on','HTTP_X_RONGKE_CLIENT_IP':'10.20.1.5'};args.update(extra)
        return RequestFactory().get('/ops/health/',**args)
    def test_verified_proxy_and_allowed_client_pass(self):
        self.assertEqual(EnterpriseBoundary(lambda r:HttpResponse('ok'))(self.request()).status_code,200)
    def test_direct_or_forged_proxy_requests_denied(self):
        for args in [{'REMOTE_ADDR':'10.20.1.5'},{'HTTP_X_RONGKE_PROXY_TOKEN':'wrong'},
                     {'HTTP_X_RONGKE_HTTPS':'off'},{'HTTP_X_RONGKE_CLIENT_IP':'10.99.0.1'},
                     {'HTTP_X_RONGKE_CLIENT_IP':'10.20.1.5, 10.99.0.1'}]:
            self.assertEqual(EnterpriseBoundary(lambda r:HttpResponse('bad'))(self.request(**args)).status_code,403)
    def test_standard_forwarded_header_cannot_replace_proxy_proof(self):
        r=self.request(HTTP_X_RONGKE_PROXY_TOKEN='',HTTP_X_FORWARDED_PROTO='https')
        self.assertEqual(EnterpriseBoundary(lambda r:HttpResponse('bad'))(r).status_code,403)

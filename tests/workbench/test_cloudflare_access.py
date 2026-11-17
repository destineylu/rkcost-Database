import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from django.http import HttpResponse
from django.test import SimpleTestCase, RequestFactory, override_settings
from backend.workbench import cloudflare_access as access
from backend.workbench.nas_middleware import NasBusinessHeaders

@override_settings(ALLOWED_HOSTS=['cost.ban-butterfly.top','nanjia-nas.tail449d27.ts.net','192.168.8.159'])
class CloudflareAccessTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from cryptography.hazmat.primitives.asymmetric import rsa
        cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.other=rsa.generate_private_key(public_exponent=65537,key_size=2048)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'access.json'
        self.config={'enabled':True,'issuer':access.ISSUER,'audience':access.AUDIENCE,'allowed_emails':['allowed@example.com']}
        self.path.write_text(json.dumps(self.config))
        self.override=override_settings(CLOUDFLARE_ACCESS_CONFIG=self.path);self.override.enable();self.addCleanup(self.override.disable)
        self.keys=patch.object(access,'key_client',return_value=SimpleNamespace(get_signing_key_from_jwt=lambda token:SimpleNamespace(key=self.key.public_key())))
        self.keys.start();self.addCleanup(self.keys.stop)

    def token(self,change=None,key=None,algorithm='RS256'):
        import jwt
        claims={'iss':access.ISSUER,'aud':[access.AUDIENCE],'sub':'test-only','email':'allowed@example.com','type':'app','iat':int(time.time())-5,'exp':int(time.time())+600}
        claims.update(change or {})
        return jwt.encode(claims,key or self.key,algorithm=algorithm,headers={'kid':'synthetic-only'})

    def request(self,token='',host=access.PUBLIC_HOST,**headers):
        return RequestFactory().get('/login/',HTTP_HOST=host,HTTP_CF_ACCESS_JWT_ASSERTION=token,**headers)

    def test_valid_token_passes_without_creating_a_django_identity(self):
        r=self.request(self.token());self.assertTrue(access.verify(r));self.assertEqual(r.cloudflare_access_identity['email'],'allowed@example.com');self.assertFalse(hasattr(r,'user'))
    def test_missing_token_is_denied(self):self.assertFalse(access.verify(self.request()))
    def test_forged_signature_is_denied(self):self.assertFalse(access.verify(self.request(self.token(key=self.other))))
    def test_wrong_issuer_is_denied(self):self.assertFalse(access.verify(self.request(self.token({'iss':'https://attacker.invalid'}))))
    def test_wrong_audience_is_denied(self):self.assertFalse(access.verify(self.request(self.token({'aud':['other-app']}))))
    def test_expired_token_is_denied(self):self.assertFalse(access.verify(self.request(self.token({'exp':int(time.time())-120}))))
    def test_future_token_is_denied(self):self.assertFalse(access.verify(self.request(self.token({'nbf':int(time.time())+120}))))
    def test_other_email_is_denied(self):self.assertFalse(access.verify(self.request(self.token({'email':'outsider@example.com'}))))
    def test_non_app_token_is_denied(self):self.assertFalse(access.verify(self.request(self.token({'type':'org'}))))
    def test_unsigned_and_hmac_tokens_are_denied(self):
        import jwt
        for t in [jwt.encode({'email':'allowed@example.com'},key='',algorithm='none'),jwt.encode({'email':'allowed@example.com'},key='synthetic-only-secret-with-at-least-32-bytes',algorithm='HS256')]:
            self.assertFalse(access.verify(self.request(t)))
    def test_missing_claims_are_denied(self):
        import jwt
        self.assertFalse(access.verify(self.request(jwt.encode({'iss':access.ISSUER,'aud':access.AUDIENCE,'exp':int(time.time())+600},self.key,algorithm='RS256'))))
    def test_disabled_public_gate_denies_even_valid_jwt(self):
        with patch.object(access,'configuration',return_value={**self.config,'enabled':False}):self.assertFalse(access.verify(self.request(self.token())))
    def test_wildcard_email_configuration_is_denied(self):
        with patch.object(access,'configuration',return_value={**self.config,'allowed_emails':['*']}):self.assertFalse(access.verify(self.request(self.token())))
    def test_missing_config_and_jwks_failure_fail_closed(self):
        with patch.object(access,'configuration',side_effect=OSError):self.assertFalse(access.verify(self.request(self.token())))
        with patch.object(access,'key_client',side_effect=OSError):self.assertFalse(access.verify(self.request(self.token())))
    def test_internal_entry_never_requires_access_configuration(self):
        with patch.object(access,'configuration',side_effect=AssertionError):
            for host in ['192.168.8.159:8911','nanjia-nas.tail449d27.ts.net:8443']:self.assertTrue(access.verify(self.request(host=host)))
    def test_cloudflare_host_rewrite_cannot_bypass_origin_gate(self):
        self.assertFalse(access.verify(self.request(host='nanjia-nas.tail449d27.ts.net:8443',HTTP_CF_CONNECTING_IP='203.0.113.1')))
    def test_middleware_rejects_before_application_and_does_not_echo_jwt(self):
        middleware=NasBusinessHeaders(lambda r:HttpResponse('must not run'))
        token=self.token(key=self.other);response=middleware(self.request(token))
        self.assertEqual(response.status_code,403);self.assertNotIn(token.encode(),response.content)
        self.assertEqual(response['Cache-Control'],'no-store, private')

import re
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.utils import timezone
from django.middleware.csrf import _does_token_match
from django.test import Client, TestCase, override_settings
from backend.settings_web_common import MIDDLEWARE
from backend.workbench import cloudflare_access as access
from . import test_cloudflare_access as fixtures

# Same middleware ordering as the NAS without requiring its production mounts.
STRICT_MIDDLEWARE = [
    'backend.workbench.nas_middleware.NasBusinessHeaders' if m.endswith('.WorkbenchHeaders')
    else 'django.middleware.csrf.CsrfViewMiddleware' if m.endswith('.LoopbackCsrfMiddleware')
    else m for m in MIDDLEWARE
]
STRICT_MIDDLEWARE.insert(STRICT_MIDDLEWARE.index('django.contrib.auth.middleware.AuthenticationMiddleware') + 1,
                         'backend.workbench.nas_middleware.PublicAccessSessionBinding')
COOKIE = 'rongke_nas_csrf'


@override_settings(MIDDLEWARE=STRICT_MIDDLEWARE, ALLOWED_HOSTS=[access.PUBLIC_HOST],
    CSRF_COOKIE_NAME=COOKIE, CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE='Lax', CSRF_COOKIE_SAMESITE='Strict',
    CSRF_FAILURE_VIEW='backend.workbench.account_views.csrf_failure')
class PublicLoginCsrfTests(TestCase):
    def setUp(self):
        self.fixture = fixtures.CloudflareAccessTests()
        # Call only the synthetic signing-key and configuration setup.
        from cryptography.hazmat.primitives.asymmetric import rsa
        self.fixture.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST=access.PUBLIC_HOST)
        self.password = 'isolated-login-fixture'
        self.user = get_user_model().objects.create_user('public-login-fixture', password=self.password)
        self.token = self.fixture.token()
        self.origin = 'https://' + access.PUBLIC_HOST

    def get(self, token=None):
        return self.client.get('/login/', secure=True, HTTP_CF_ACCESS_JWT_ASSERTION=self.token if token is None else token)

    def submit(self, form_token, token=None, origin=None):
        return self.client.post('/login/', {'username': self.user.username, 'password': self.password,
            'csrfmiddlewaretoken': form_token}, secure=True, HTTP_ORIGIN=origin or self.origin,
            HTTP_CF_ACCESS_JWT_ASSERTION=self.token if token is None else token)

    def form_token(self, response):
        return re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', response.content)[1].decode()

    def test_added_email_legacy_denies_before_csrf_access_mode_issues_cookie(self):
        added = self.fixture.token({'email':'newly-added@example.com','sub':'new-person'})
        denied = self.get(added)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn(COOKIE, denied.cookies)
        self.fixture.path.write_text(__import__('json').dumps({**self.fixture.config, 'email_policy':'access_application'}))
        allowed = self.get(added)
        self.assertEqual(allowed.status_code, 200)
        self.assertTrue(allowed.cookies[COOKIE]['secure'])
        self.assertFalse(allowed.cookies[COOKIE]['domain'])
        self.assertTrue(_does_token_match(self.form_token(allowed), allowed.cookies[COOKIE].value))
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.get('').status_code,403)
        self.assertEqual(self.get(self.fixture.token({'aud':['other-app']})).status_code,403)

    def test_masks_change_per_tab_and_login_rotates_cookie_stale_post_recovers(self):
        left = self.form_token(self.get())
        right = self.form_token(self.get())
        before = self.client.cookies[COOKIE].value
        self.assertNotEqual(left, right)
        self.assertTrue(all(_does_token_match(token, before) for token in (left, right)))
        self.assertEqual(self.submit(left).status_code,302)
        self.assertNotEqual(before, self.client.cookies[COOKIE].value)
        rejected = self.submit(right)
        self.assertContains(rejected,'重新打开登录页',status_code=403)
        self.assertEqual(self.client.session['_auth_user_id'],str(self.user.pk))

    def test_cookie_is_required_and_wrong_origin_still_denied(self):
        token = self.form_token(self.get())
        self.assertContains(self.submit(token,origin='https://foreign.invalid'),'重新打开登录页',status_code=403)
        del self.client.cookies[COOKIE]
        self.assertContains(self.submit(token),'重新打开登录页',status_code=403)
        self.assertNotIn('_auth_user_id',self.client.session)

    def test_reauth_as_same_subject_keeps_cookie_but_subject_switch_drops_session(self):
        form = self.form_token(self.get())
        before = self.client.cookies[COOKIE].value
        refreshed = self.fixture.token({'exp':int(__import__('time').time())+300})
        self.assertTrue(_does_token_match(self.form_token(self.get(refreshed)),before))
        self.assertEqual(self.submit(form,refreshed).status_code,302)
        switched = self.fixture.token({'sub':'second-subject'})
        self.assertEqual(self.get(switched).status_code,302)
        self.assertNotIn('_auth_user_id',self.client.session)
        self.assertEqual(self.get(switched).status_code,200)


    def test_missing_or_expired_app_session_is_distinct_from_access_denial(self):
        def menu(token):
            return self.client.get('/quotations/', secure=True, HTTP_CF_ACCESS_JWT_ASSERTION=token)

        with self.assertLogs('backend.workbench.nas_middleware', level='INFO') as missing:
            response = menu(self.token)
        self.assertEqual(response['Location'], '/login/?next=/quotations/')
        self.assertIn('access_login_required session_cookie_present=False', missing.output[0])

        response = self.submit(self.form_token(self.get()))
        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(cookie['samesite'], 'Lax')
        self.assertTrue(cookie['secure'] and cookie['httponly'])
        self.assertFalse(cookie['domain'])
        self.assertEqual(response.cookies[COOKIE]['samesite'], 'Strict')

        with self.assertLogs('backend.workbench.nas_middleware', level='WARNING') as denied:
            response = menu('')
        self.assertEqual(response.status_code, 403)
        self.assertIn('access_origin_denied assertion_present=False', denied.output[0])
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertEqual(menu(self.token).status_code, 200)

        Session.objects.filter(session_key=self.client.session.session_key).update(expire_date=timezone.now())
        with self.assertLogs('backend.workbench.nas_middleware', level='INFO') as expired:
            response = menu(self.token)
        self.assertEqual(response['Location'], '/login/?next=/quotations/')
        self.assertIn('access_login_required session_cookie_present=True', expired.output[0])

    def test_business_403_does_not_log_out_a_public_user(self):
        self.assertEqual(self.submit(self.form_token(self.get())).status_code, 302)
        session_cookie = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        response = self.client.get('/suppliers/', secure=True, HTTP_CF_ACCESS_JWT_ASSERTION=self.token)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
        self.assertEqual(self.client.cookies[settings.SESSION_COOKIE_NAME].value, session_cookie)
        self.assertEqual(self.client.session['_auth_user_id'], str(self.user.pk))

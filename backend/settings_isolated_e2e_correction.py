"""ISOLATED_TEST_ONLY registry-mode settings for quotation write E2E."""
from pathlib import Path
from .settings_web_common import *

ISOLATED_ROOT = Path(__file__).resolve().parents[1] / 'AI-PRE-ACCEPTANCE-01' / 'isolated-write-e2e-correction'
ISOLATED_ROOT.mkdir(parents=True, exist_ok=True)
DATABASE_PATH = ISOLATED_ROOT / 'ISOLATED_TEST_ONLY_V2.sqlite3'
if DATABASE_PATH.name in {'registry.sqlite3', 'demo.sqlite3'} or 'runtime' in {p.lower() for p in DATABASE_PATH.parts}:
    raise RuntimeError('Refusing non-isolated database path')
SECRET_KEY = 'ISOLATED_TEST_ONLY-V2-do-not-deploy'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': DATABASE_PATH, 'OPTIONS': {'timeout': 15}}}
WORKBENCH_MODE = 'registry'
WORKBENCH_ROOT = ISOLATED_ROOT
SESSION_COOKIE_NAME = 'isolated_e2e_v2_session'
CSRF_COOKIE_NAME = 'isolated_e2e_v2_csrf'
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'testserver']
ROOT_URLCONF = 'backend.urls_web'
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'isolated-e2e-v2-cache'}}

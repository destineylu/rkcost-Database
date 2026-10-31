"""ISOLATED_TEST_ONLY settings for the mainline write E2E acceptance run."""
from pathlib import Path

from .settings_web_common import *

ISOLATED_ROOT = Path(__file__).resolve().parents[1] / 'AI-PRE-ACCEPTANCE-01' / 'isolated-write-e2e'
ISOLATED_ROOT.mkdir(parents=True, exist_ok=True)
DATABASE_PATH = ISOLATED_ROOT / 'ISOLATED_TEST_ONLY.sqlite3'
if DATABASE_PATH.name in {'registry.sqlite3', 'demo.sqlite3'}:
    raise RuntimeError('Refusing a non-isolated database filename')
if 'runtime' in {part.lower() for part in DATABASE_PATH.parts}:
    raise RuntimeError('Refusing a runtime database path')

SECRET_KEY = 'ISOLATED_TEST_ONLY-do-not-deploy'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': DATABASE_PATH,
                         'OPTIONS': {'timeout': 15}}}
INSTALLED_APPS = INSTALLED_APPS
ROOT_URLCONF = 'backend.urls_web'
MIDDLEWARE = [
    'backend.workbench.middleware.WorkbenchHeaders',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'backend.workbench.middleware.LoopbackCsrfMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
]
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'testserver']
WORKBENCH_MODE = 'isolated'
WORKBENCH_ROOT = ISOLATED_ROOT
SESSION_COOKIE_NAME = 'isolated_e2e_session'
CSRF_COOKIE_NAME = 'isolated_e2e_csrf'
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
DEFAULT_FILE_STORAGE = 'django.core.files.storage.FileSystemStorage'
STATIC_URL = '/static/'
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
                      'LOCATION': 'isolated-e2e-cache'}}

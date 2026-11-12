"""Opt-in NAS/Docker demo only; never reuses the Windows business registry."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from .settings_web_common import *

if os.environ.get('RONGKE_NAS_DEMO_ONLY') != '1':
    raise ImproperlyConfigured('NAS demo requires explicit RONGKE_NAS_DEMO_ONLY=1')
NAS_DATA = Path(os.environ.get('RONGKE_NAS_DATA', '/data')).resolve()
if NAS_DATA != Path('/data') or not (NAS_DATA / 'NAS_DEMO_ONLY').is_file():
    raise ImproperlyConfigured('NAS demo isolated data marker missing')
WORKBENCH_MODE = 'demo'
WORKBENCH_ROOT = NAS_DATA / 'runtime'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3',
                         'NAME': NAS_DATA / 'nas-demo.sqlite3',
                         'OPTIONS': {'timeout': 15, 'transaction_mode': 'IMMEDIATE'}}}
key_path = NAS_DATA / 'private' / 'session.key'
if key_path.is_symlink() or not key_path.is_file():
    raise ImproperlyConfigured('Missing private NAS demo session key')
SECRET_KEY = key_path.read_text(encoding='ascii').strip()
if len(SECRET_KEY) < 48:
    raise ImproperlyConfigured('Invalid NAS demo session key')
DEBUG = False
ALLOWED_HOSTS = ['127.0.0.1', 'localhost']
MIDDLEWARE = ['backend.workbench.middleware.NasDemoHeaders' if m ==
              'backend.workbench.middleware.WorkbenchHeaders' else m for m in MIDDLEWARE]
SESSION_COOKIE_NAME = 'rongke_nas_demo'
CSRF_COOKIE_NAME = 'rongke_nas_demo_csrf'
PDF_OCR_DISABLED = True
PDF_QUOTATION_WORK_PAUSED = True
DOCUMENT_PERMISSIONS_ENABLED = True
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
origin = os.environ.get('RONGKE_NAS_PUBLIC_ORIGIN', '').strip().rstrip('/')
if origin:
    parts = urlsplit(origin)
    if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
            or parts.path or parts.query or parts.fragment):
        raise ImproperlyConfigured('NAS public origin must be one exact HTTPS root')
    ALLOWED_HOSTS.append(parts.hostname)
    CSRF_TRUSTED_ORIGINS = [origin]
    if os.environ.get('RONGKE_NAS_TRUST_PROXY') != '1':
        raise ImproperlyConfigured('HTTPS reverse proxy requires explicit RONGKE_NAS_TRUST_PROXY=1')
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    WORKBENCH_REFERRER_POLICY = 'same-origin'

"""Independent real-data NAS copy; never imports Windows runtime settings."""
import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from .settings_web_common import *

NAS_ROOT = Path('/data')
if not (NAS_ROOT / 'NAS_BUSINESS_COPY').is_file():
    raise ImproperlyConfigured('NAS business copy marker is required')
WORKBENCH_MODE = 'registry'
WORKBENCH_LIFECYCLE = 'nas-validation'
WORKBENCH_ROOT = NAS_ROOT / 'runtime'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': NAS_ROOT / 'database/registry.sqlite3',
                         'OPTIONS': {'timeout': 30, 'transaction_mode': 'IMMEDIATE'}}}
SECRET_KEY = Path('/config/session.key').read_text(encoding='ascii').strip()
if len(SECRET_KEY) < 48:
    raise ImproperlyConfigured('Independent NAS secret is missing')
DEBUG = False
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '192.168.8.159', '100.108.16.51', 'nanjia-nas.tail449d27.ts.net']
ALLOWED_HOSTS.append('cost.ban-butterfly.top')
CLOUDFLARE_ACCESS_CONFIG = Path('/config/cloudflare-access.json')
MIDDLEWARE = [('backend.workbench.nas_middleware.NasBusinessHeaders' if m.endswith('.WorkbenchHeaders') else
               'django.middleware.csrf.CsrfViewMiddleware' if m.endswith('.LoopbackCsrfMiddleware') else m) for m in MIDDLEWARE]
MIDDLEWARE.insert(MIDDLEWARE.index('django.contrib.auth.middleware.AuthenticationMiddleware') + 1,
                  'backend.workbench.nas_middleware.PublicAccessSessionBinding')
MIDDLEWARE.append('django.middleware.clickjacking.XFrameOptionsMiddleware')
CSRF_FAILURE_VIEW = 'backend.workbench.account_views.csrf_failure'
SOURCE_HOME = Path('/originals')
LEGACY_SOURCE_ROOTS = (r'D:\程序\database\融科', r'D:\程序\cost-database\融科')
NAS_SOURCE_PATH_MAP = Path('/config/source-path-map.json')
DOCUMENT_SOURCE_READ_ROOTS = (WORKBENCH_ROOT,)
DOCUMENT_PERMISSIONS_ENABLED = True
PDF_OCR_DISABLED = True
PDF_QUOTATION_WORK_PAUSED = True
SESSION_COOKIE_NAME = 'rongke_nas_session'
CSRF_COOKIE_NAME = 'rongke_nas_csrf'
SESSION_COOKIE_SECURE = True
# Access returns from a separate site in a top-level GET. Keep the existing
# signed-in session across that navigation; cross-site POST still needs CSRF.
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SECURE_SSL_REDIRECT = True
SECURE_HSTS_SECONDS = 300
# Private IP/Tailnet deployment: deliberately do not claim all subdomains or request public preload.
SILENCED_SYSTEM_CHECKS = ['security.W005', 'security.W021']
SECURE_REDIRECT_EXEMPT = [r'^ops/health/$']
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
CSRF_TRUSTED_ORIGINS = ['https://192.168.8.159:8911', 'https://100.108.16.51:8911',
                        'https://nanjia-nas.tail449d27.ts.net:8443']
CSRF_TRUSTED_ORIGINS.append('https://cost.ban-butterfly.top')
WORKBENCH_REFERRER_POLICY = 'same-origin'
DATA_UPLOAD_MAX_NUMBER_FILES = 1
FILE_UPLOAD_TEMP_DIR = '/tmp'
EMBEDDING_ENDPOINT = 'http://embedding:8081/v1/embeddings'
EMBEDDING_KEY_FILE = Path('/config/embedding.key')
NAS_DEPLOYMENT = True
OFFICE_PREVIEW_ROOT = os.environ.get('OFFICE_PREVIEW_ROOT')
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 12}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'}]
LOGGING['handlers']['file'] = {'class': 'logging.handlers.RotatingFileHandler', 'filename': '/logs/application.log',
                              'maxBytes': 10000000, 'backupCount': 5, 'formatter': 'standard'}
LOGGING['formatters'] = {'standard': {'format': '{asctime} {levelname} {name} {message}', 'style': '{'}}
LOGGING['root'] = {'handlers': ['stderr', 'file'], 'level': 'INFO'}

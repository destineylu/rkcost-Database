"""Permissions acceptance on 8899. Uses only a private database and writable runtime."""
import secrets
from pathlib import Path
from .settings_web_common import *
BASE_DIR = Path(__file__).resolve().parents[1]
PERMISSIONS_PREVIEW_ROOT = BASE_DIR / 'tmp' / 'permissions-preview'
WORKBENCH_ROOT = PERMISSIONS_PREVIEW_ROOT / 'runtime'
WORKBENCH_ROOT.mkdir(parents=True, exist_ok=True)
key = WORKBENCH_ROOT / 'permissions-session.key'
if not key.exists():
    key.write_text(secrets.token_urlsafe(48), encoding='ascii')
SECRET_KEY = key.read_text(encoding='ascii').strip()
DATABASES = {'default': {'ENGINE':'django.db.backends.sqlite3','NAME':PERMISSIONS_PREVIEW_ROOT/'preview.sqlite3',
    'OPTIONS':{'timeout':15,'transaction_mode':'IMMEDIATE'}}}
WORKBENCH_MODE='registry'
TIME_ZONE='America/Los_Angeles'
DOCUMENT_PERMISSIONS_ENABLED=True
DATA_UPLOAD_MAX_NUMBER_FILES=1
DEPLOYMENT_REHEARSAL=True
PDF_QUOTATION_WORK_PAUSED=True
PDF_OCR_DISABLED=True
DOCUMENT_SOURCE_PROJECT = Path(r'D:\程序\cost-database')
SOURCE_HOME = DOCUMENT_SOURCE_PROJECT / '融科'
LEGACY_SOURCE_ROOTS = (r'D:\程序\database\融科', str(SOURCE_HOME))
DOCUMENT_SOURCE_READ_ROOTS = (DOCUMENT_SOURCE_PROJECT/'tmp'/'uiux'/'runtime', DOCUMENT_SOURCE_PROJECT/'runtime'/'registry')
SOURCE_CONSOLIDATION_MAP=WORKBENCH_ROOT/'source-consolidation'/'path_map.json'
SESSION_COOKIE_NAME='cost_permissions_preview_session'
CSRF_COOKIE_NAME='cost_permissions_preview_csrf'
SESSION_COOKIE_SECURE=False
CSRF_COOKIE_SECURE=False
WORKBENCH_REFERRER_POLICY='same-origin'
ALLOWED_HOSTS=['127.0.0.1','localhost','[::1]','testserver','nexus.tail449d27.ts.net']
CSRF_TRUSTED_ORIGINS=['https://nexus.tail449d27.ts.net','https://nexus.tail449d27.ts.net:8443']
SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO','https')
FRAMEWORK_AGREEMENT_ROOT=None

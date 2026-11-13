"""Supplier cockpit development preview (port 8897): private database copy and runtime, nothing shared with 8886/8899.

Database: tmp/cockpit/registry.sqlite3, a SQLite backup-API copy of the 8899 preview database.
Originals are read (never written) from the main project's 融科 folder, exactly as the permissions preview does.
"""
import secrets
from pathlib import Path
from .settings_web_common import *  # noqa: F401,F403
BASE_DIR = Path(__file__).resolve().parents[1]
COCKPIT_ROOT = BASE_DIR / 'tmp' / 'cockpit'
WORKBENCH_ROOT = COCKPIT_ROOT / 'runtime'
WORKBENCH_ROOT.mkdir(parents=True, exist_ok=True)
_key = WORKBENCH_ROOT / 'cockpit-session.key'
if not _key.exists():
    _key.write_text(secrets.token_urlsafe(48), encoding='ascii')
SECRET_KEY = _key.read_text(encoding='ascii').strip()
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': COCKPIT_ROOT / 'registry.sqlite3',
                         'OPTIONS': {'timeout': 15, 'transaction_mode': 'IMMEDIATE'}}}
WORKBENCH_MODE = 'registry'
DOCUMENT_PERMISSIONS_ENABLED = True
DATA_UPLOAD_MAX_NUMBER_FILES = 1
PDF_QUOTATION_WORK_PAUSED = True
PDF_OCR_DISABLED = True
DOCUMENT_SOURCE_PROJECT = Path(r'D:\程序\cost-database')
SOURCE_HOME = DOCUMENT_SOURCE_PROJECT / '融科'
LEGACY_SOURCE_ROOTS = (r'D:\程序\database\融科', str(SOURCE_HOME))
DOCUMENT_SOURCE_READ_ROOTS = (DOCUMENT_SOURCE_PROJECT / 'tmp' / 'uiux' / 'runtime', DOCUMENT_SOURCE_PROJECT / 'runtime' / 'registry')
SOURCE_CONSOLIDATION_MAP = WORKBENCH_ROOT / 'source-consolidation' / 'path_map.json'
SESSION_COOKIE_NAME = 'cost_cockpit_session'
CSRF_COOKIE_NAME = 'cost_cockpit_csrf'
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
WORKBENCH_REFERRER_POLICY = 'same-origin'
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', '[::1]', 'testserver']
FRAMEWORK_AGREEMENT_ROOT = None
DEBUG = False

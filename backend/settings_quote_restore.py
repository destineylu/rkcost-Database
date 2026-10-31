"""Loopback-only, persistent synthetic quotation acceptance copy."""
from pathlib import Path
from .settings_web_common import *

WORKBENCH_ROOT = Path(__file__).resolve().parents[1] / 'runtime' / 'ui-quote-restore' / 'quotation'
WORKBENCH_MODE = 'registry'
QUOTATION_DEMO_ONLY = True
QUOTATION_DEMO_URL = 'http://127.0.0.1:8895/quotations/'
SECRET_KEY = (WORKBENCH_ROOT / 'session.key').read_text(encoding='ascii')
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': WORKBENCH_ROOT / 'isolated-quotation.sqlite3', 'OPTIONS': {'timeout': 15}}}
SESSION_COOKIE_NAME = 'quote_restore_session'
CSRF_COOKIE_NAME = 'quote_restore_csrf'
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False


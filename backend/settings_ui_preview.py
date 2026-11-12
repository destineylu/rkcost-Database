"""Local UI preview on 8899: registry code paths, isolated from the 8876 service.

Database: a disposable copy (tmp/uiux/registry-preview.sqlite3).
Runtime: tmp/uiux/runtime — evidence/ocr/data-completion are hard links to the
write-once registry stores; caches, uploads, backups and logs are private copies.
Originals are read from the project copy <project>\\融科 (backend/ingestion/source_paths.py).
"""
import os
import secrets
from pathlib import Path
os.environ.setdefault('WORKBENCH_MODE', 'registry')
from .settings_workbench import *  # noqa: E402,F401,F403

_PREVIEW = Path(__file__).resolve().parents[1] / 'tmp' / 'uiux'
WORKBENCH_ROOT = _PREVIEW / 'runtime'
WORKBENCH_ROOT.mkdir(parents=True, exist_ok=True)
_key = WORKBENCH_ROOT / 'web-session.key'
if not _key.exists():
    _key.write_text(secrets.token_urlsafe(48), encoding='ascii')
SECRET_KEY = _key.read_text(encoding='ascii').strip()
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': _PREVIEW / 'registry-preview.sqlite3',
                         'OPTIONS': {'timeout': 15, 'transaction_mode': 'IMMEDIATE'}}}
SESSION_COOKIE_NAME = 'cost_preview_session'
CSRF_COOKIE_NAME = 'cost_preview_csrf'
FRAMEWORK_AGREEMENT_ROOT = os.environ.get('FRAMEWORK_AGREEMENT_ROOT') or None
# Only the 8899 isolated preview activates the integrated document authorization.
# Production settings and the 8886 registry database are deliberately unchanged.
DOCUMENT_PERMISSIONS_ENABLED = True
DATA_UPLOAD_MAX_NUMBER_FILES = 1
DOCUMENT_SOURCE_READ_ROOTS = (WORKBENCH_ROOT, Path(__file__).resolve().parents[1] / 'runtime' / 'registry')
DEBUG = False
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', '[::1]', 'nexus.tail449d27.ts.net']
CSRF_TRUSTED_ORIGINS = [
    'https://nexus.tail449d27.ts.net',
    'https://nexus.tail449d27.ts.net:8443',
]
# Keep Referer/Origin for same-origin HTTPS login/forms without sending any
# referrer to other sites. The former no-referrer policy caused Origin: null
# on browser form POSTs, and Django correctly rejected those with HTTP 403.
WORKBENCH_REFERRER_POLICY = 'same-origin'
# Tailscale Serve terminates TLS and forwards to 127.0.0.1:8899.
# Keep runserver bound to loopback. WorkbenchHeaders is first in MIDDLEWARE
# and rejects non-loopback peers before any forwarded header is consumed.
# Local processes are part of this trust boundary.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
# Both local HTTP debugging and tailnet HTTPS must retain working sessions.
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False

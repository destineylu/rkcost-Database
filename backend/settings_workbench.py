"""Explicit local-only HTTP app. Demo never reads the real registry database."""
import os
import secrets
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from .settings_web_common import *

WORKBENCH_MODE=os.environ.get('WORKBENCH_MODE','demo')
if WORKBENCH_MODE not in ['demo','registry']:raise ImproperlyConfigured('WORKBENCH_MODE must be demo or registry')
WORKBENCH_ROOT=Path(__file__).resolve().parents[1]/'runtime'/('workbench-demo' if WORKBENCH_MODE=='demo' else 'registry')
WORKBENCH_ROOT.mkdir(parents=True,exist_ok=True)
secret_path=WORKBENCH_ROOT/'web-session.key'
try:
    with secret_path.open('x',encoding='ascii') as stream:stream.write(secrets.token_urlsafe(48))
except FileExistsError:pass
if secret_path.is_symlink():raise ImproperlyConfigured('Linked session key not allowed')
SECRET_KEY=secret_path.read_text(encoding='ascii').strip()
if len(SECRET_KEY)<48:raise ImproperlyConfigured('Invalid local session key')
DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':WORKBENCH_ROOT/('demo.sqlite3' if WORKBENCH_MODE=='demo' else 'registry.sqlite3'),'OPTIONS':{'timeout':15}}}
# A local development owner can have broad debug privileges, but deployment
# must explicitly switch the RK identity back to one production reviewer role.
# User-requested pause: preserve legacy PDF evidence, do not promote PDF OCR workflows.
PDF_QUOTATION_WORK_PAUSED=True
# Native Excel is the primary price basis; no new PDF OCR is produced by this runtime.
PDF_OCR_DISABLED=True
WORKBENCH_LIFECYCLE=os.environ.get('WORKBENCH_LIFECYCLE','development')
if WORKBENCH_LIFECYCLE not in ('development','production'):
    raise ImproperlyConfigured('Unknown workbench lifecycle state')
if WORKBENCH_MODE=='registry' and WORKBENCH_LIFECYCLE=='production':
    import json as _json
    import sqlite3 as _sqlite3
    _marker=WORKBENCH_ROOT/'rk-access-lifecycle.json'
    if not _marker.is_file():
        raise ImproperlyConfigured('Production requires an explicitly completed RK reviewer-role transition')
    _state=_json.loads(_marker.read_text(encoding='utf8'))
    if _state.get('phase')!='production' or _state.get('production_RK_role') not in ('first','second'):
        raise ImproperlyConfigured('Cannot deploy while RK development-administrator access is enabled')
    _db=_sqlite3.connect('file:'+ (WORKBENCH_ROOT/'registry.sqlite3').resolve().as_posix()+'?mode=ro',uri=True)
    try:
        _rk=_db.execute("SELECT is_staff,is_superuser FROM auth_user WHERE username='RK' AND is_active=1").fetchone()
    finally:_db.close()
    if _rk is None or _rk!=(0,0):
        raise ImproperlyConfigured('RK must have no Django staff/superuser privileges in production')
SESSION_COOKIE_NAME='cost_'+WORKBENCH_MODE+'_session'
CSRF_COOKIE_NAME='cost_'+WORKBENCH_MODE+'_csrf'
# Loopback HTTP only. A shared/public deployment needs separate TLS settings.
SESSION_COOKIE_SECURE=False
CSRF_COOKIE_SECURE=False


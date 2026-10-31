"""Memory-only HTTP and CSRF tests. No real documents or accounts."""
from pathlib import Path
from .settings_web_common import *
SECRET_KEY='isolated-synthetic-workbench-test-key-only'
DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'}}
WORKBENCH_MODE='demo'
WORKBENCH_ROOT=Path(__file__).resolve().parents[1]/'tmp/web-tests'
ALLOWED_HOSTS=['testserver','127.0.0.1','localhost']
SESSION_COOKIE_NAME='cost_test_session'
CSRF_COOKIE_NAME='cost_test_csrf'


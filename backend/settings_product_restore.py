"""Independent copy of the product demo; original demo database stays untouched."""
from .settings_quote_restore import *

WORKBENCH_ROOT = WORKBENCH_ROOT.parent / 'product'
WORKBENCH_MODE = 'demo'
QUOTATION_DEMO_ONLY = False
SECRET_KEY = (WORKBENCH_ROOT / 'session.key').read_text(encoding='ascii')
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': WORKBENCH_ROOT / 'isolated-product.sqlite3', 'OPTIONS': {'timeout': 15}}}
SESSION_COOKIE_NAME = 'product_restore_session'
CSRF_COOKIE_NAME = 'product_restore_csrf'


"""Explicit local registry sandbox. NOT the production database or a web server."""
from pathlib import Path
from .settings_common import *

SECRET_KEY = 'T06-command-line-registry-no-http-sessions'
REGISTRY_ROOT = Path(__file__).resolve().parents[1] / 'runtime' / 'registry'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': REGISTRY_ROOT / 'registry.sqlite3'}}

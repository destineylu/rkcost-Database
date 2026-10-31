"""Isolated, in-memory schema checks only; not an application deployment."""
from .settings_common import *

SECRET_KEY = 'T05-isolated-test-fixture-not-a-deployment-key'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}

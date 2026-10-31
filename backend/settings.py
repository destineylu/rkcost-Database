"""PostgreSQL settings, fail closed instead of silently selecting a local database."""
import os
from django.core.exceptions import ImproperlyConfigured
from .settings_common import *


def required(name):
    value = os.environ.get(name)
    if not value:
        raise ImproperlyConfigured(f'{name} required; T05 tests use backend.settings_test explicitly')
    return value


SECRET_KEY = required('APP_SECRET_KEY')
DATABASES = {'default': {'ENGINE': 'django.db.backends.postgresql',
                        'NAME': required('DB_NAME'), 'USER': required('DB_USER'),
                        'PASSWORD': required('DB_PASSWORD'),
                        'HOST': required('DB_HOST'), 'PORT': os.environ.get('DB_PORT', '5432')}}

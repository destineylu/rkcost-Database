INSTALLED_APPS = ['django.contrib.auth', 'django.contrib.contenttypes', 'backend.core', 'backend.quotation', 'backend.suppliers']
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
USE_TZ = True
TIME_ZONE = 'UTC'
ROOT_URLCONF = 'backend.urls'
DEBUG = False
ALLOWED_HOSTS = []
# T05 has no HTTP handlers. Session/CSRF and roles are implemented with the workbench.
MIDDLEWARE = []

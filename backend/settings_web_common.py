"""HTTP settings shared by the explicitly local workbench and isolated tests."""
from .settings_common import *

INSTALLED_APPS = INSTALLED_APPS + ['django.contrib.sessions','django.contrib.messages','backend.workbench']
ROOT_URLCONF = 'backend.urls_web'
MIDDLEWARE = ['backend.workbench.middleware.WorkbenchHeaders','django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware','django.middleware.common.CommonMiddleware',
    'backend.workbench.middleware.LoopbackCsrfMiddleware','django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware','backend.workbench.document_middleware.DocumentPermissionsMiddleware']
TEMPLATES = [{'BACKEND':'django.template.backends.django.DjangoTemplates','APP_DIRS':True,
    'OPTIONS':{'context_processors':['django.template.context_processors.request',
        'django.contrib.auth.context_processors.auth','django.contrib.messages.context_processors.messages',
        'backend.workbench.context.workbench_context']}}]
LOGIN_URL='/login/'
LOGIN_REDIRECT_URL='/'
LOGOUT_REDIRECT_URL='/login/'
ALLOWED_HOSTS=['127.0.0.1','localhost','[::1]']
SESSION_COOKIE_HTTPONLY=True
SESSION_COOKIE_SAMESITE='Strict'
CSRF_COOKIE_SAMESITE='Strict'
SESSION_EXPIRE_AT_BROWSER_CLOSE=True
SESSION_COOKIE_AGE=28800
SECURE_CONTENT_TYPE_NOSNIFF=True
X_FRAME_OPTIONS='DENY'
DATA_UPLOAD_MAX_MEMORY_SIZE=128*1024
DATA_UPLOAD_MAX_NUMBER_FIELDS=600  # up to 500 selected price rows plus bounded form metadata
FILE_UPLOAD_MAX_MEMORY_SIZE=0
CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache','LOCATION':'workbench-local'}}
LOGGING={'version':1,'disable_existing_loggers':False,'handlers':{'stderr':{'class':'logging.StreamHandler'}},
    'loggers':{'django.security.csrf':{'handlers':['stderr'],'level':'WARNING','propagate':False}}}


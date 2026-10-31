"""Existing SQLite + HTTPS review profile; no implicit network activation."""
from .settings_web_common import *
from .operations.enterprise import load_config
from pathlib import Path
import os
from django.core.exceptions import ImproperlyConfigured

_config_path=os.environ.get('RONGKE_ENTERPRISE_CONFIG')
if not _config_path:raise ImproperlyConfigured('RONGKE_ENTERPRISE_CONFIG is required; no fallback to local Registry')
_enterprise=load_config(_config_path)
WORKBENCH_MODE='registry'
WORKBENCH_ROOT=_enterprise['runtime']
DEPLOYMENT_REHEARSAL=_enterprise['mode']=='rehearsal'
BUSINESS_SIMULATION_ONLY=DEPLOYMENT_REHEARSAL
WORKBENCH_LIFECYCLE='rehearsal' if DEPLOYMENT_REHEARSAL else 'production'
PDF_QUOTATION_WORK_PAUSED=True
DATABASES={'default':_enterprise['database']}
SECRET_KEY=_enterprise['secret_key'];DEBUG=False
ENTERPRISE_PROXY_TOKEN=_enterprise['proxy_token']
ENTERPRISE_CLIENT_NETWORKS=[str(n) for n in _enterprise['networks']]
ALLOWED_HOSTS=[_enterprise['host']]
CSRF_TRUSTED_ORIGINS=[_enterprise['origin']]
MIDDLEWARE=['backend.operations.logging.AccessLog','backend.operations.enterprise_middleware.EnterpriseBoundary']+[
    m.replace('backend.workbench.middleware.LoopbackCsrfMiddleware','django.middleware.csrf.CsrfViewMiddleware')
    for m in MIDDLEWARE if m!='backend.workbench.middleware.WorkbenchHeaders']
SESSION_COOKIE_NAME='rongke_enterprise_rehearsal' if DEPLOYMENT_REHEARSAL else '__Host-rongke_session'
CSRF_COOKIE_NAME='rongke_enterprise_rehearsal_csrf' if DEPLOYMENT_REHEARSAL else '__Host-rongke_csrf'
SESSION_COOKIE_SECURE=True;CSRF_COOKIE_SECURE=True
SECURE_PROXY_SSL_HEADER=('HTTP_X_RONGKE_HTTPS','on')
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=300 if DEPLOYMENT_REHEARSAL else 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS=False;SECURE_HSTS_PRELOAD=False
_logs=WORKBENCH_ROOT/'operations/logs';_logs.mkdir(parents=True,exist_ok=True)
LOGGING={'version':1,'disable_existing_loggers':False,
    'formatters':{'safe':{'()':'backend.operations.logging.SafeFormatter','format':'{asctime} {levelname} {name} {message}','style':'{'}},
    'handlers':{k:{'class':'logging.handlers.RotatingFileHandler','filename':str(_logs/(k+'.log')),'maxBytes':5*1024*1024,'backupCount':5,'encoding':'utf-8','formatter':'safe'} for k in ['service','access']},
    'loggers':{'rongke.access':{'handlers':['access'],'level':'INFO','propagate':False},'django':{'handlers':['service'],'level':'ERROR','propagate':False},'waitress':{'handlers':['service'],'level':'WARNING','propagate':False}}}

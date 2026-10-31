"""Managed loopback serving; preserves original business lifecycle gate."""
from .settings_workbench import *
import os

# Isolation for operations rehearsal is explicit and cannot point at real runtime.
_isolation=os.environ.get('RONGKE_OPERATIONS_ISOLATION')
if _isolation:
    _path=Path(_isolation).resolve()
    _allowed=Path(__file__).resolve().parents[1]/'tmp'/'operations-hardening'
    if not _path.is_relative_to(_allowed.resolve()):raise ImproperlyConfigured('Invalid operations isolation root')
    WORKBENCH_ROOT=_path
    DATABASES['default']['NAME']=_path/'registry.sqlite3'
    SESSION_COOKIE_NAME='cost_operations_isolated'
    CSRF_COOKIE_NAME='cost_operations_isolated_csrf'
DEBUG=False
# Acquire the SQLite write reservation before business transactions read their
# version/actor state. This avoids DEFERRED lock-upgrade deadlocks; it is not a
# substitute for a PostgreSQL deployment or an unlimited concurrency guarantee.
DATABASES['default']['OPTIONS']['transaction_mode']='IMMEDIATE'
_logs=WORKBENCH_ROOT/'operations'/'logs';_logs.mkdir(parents=True,exist_ok=True)
MIDDLEWARE=['backend.operations.logging.AccessLog']+MIDDLEWARE
LOGGING={'version':1,'disable_existing_loggers':False,
    'formatters':{'safe':{'()':'backend.operations.logging.SafeFormatter','format':'{asctime} {levelname} {name} {message}','style':'{'}},
    'handlers':{'operations':{'class':'logging.handlers.RotatingFileHandler','filename':str(_logs/'service.log'),'maxBytes':5*1024*1024,'backupCount':5,'encoding':'utf-8','formatter':'safe'},
                'access':{'class':'logging.handlers.RotatingFileHandler','filename':str(_logs/'access.log'),'maxBytes':5*1024*1024,'backupCount':5,'encoding':'utf-8','formatter':'safe'}},
    'loggers':{'rongke.access':{'handlers':['access'],'level':'INFO','propagate':False},
               'rongke.operations':{'handlers':['operations'],'level':'INFO','propagate':False},
               'django':{'handlers':['operations'],'level':'ERROR','propagate':False},
               'waitress':{'handlers':['operations'],'level':'WARNING','propagate':False}}}

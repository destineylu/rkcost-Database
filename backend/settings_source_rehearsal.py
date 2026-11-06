"""Source-consolidation rehearsal: the preview code paths against a hard-linked mirror of 融科 and a database copy.

Everything lives under tmp/source-dedup (checked below); the real 融科 folders, the formal registry and the
8899 preview database are never written. Not a web server: used by the Django test client and commands.
"""
import os
from pathlib import Path
os.environ.setdefault('WORKBENCH_MODE', 'registry')
from .settings_ui_preview import *  # noqa: E402,F401,F403
from django.core.exceptions import ImproperlyConfigured  # noqa: E402

_REHEARSAL = (Path(__file__).resolve().parents[1] / 'tmp' / 'source-dedup').resolve()
_root = Path(os.environ.get('SOURCE_REHEARSAL_ROOT', _REHEARSAL / 'rehearsal')).resolve()
if not _root.is_relative_to(_REHEARSAL):
    raise ImproperlyConfigured('The source rehearsal must stay under tmp/source-dedup')
WORKBENCH_ROOT = _root / 'runtime'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': _root / 'registry.sqlite3', 'OPTIONS': {'timeout': 15}}}
SOURCE_HOME = _root / 'mirror' / '融科'
SOURCE_CONSOLIDATION_MAP = _root / 'path_map.json'
SESSION_COOKIE_NAME = 'cost_source_rehearsal_session'
CSRF_COOKIE_NAME = 'cost_source_rehearsal_csrf'

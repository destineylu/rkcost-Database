"""Build the isolated 8899 preview from the current registry, without touching it.

- Database: online SQLite backup of runtime/registry/registry.sqlite3 (read-only open)
  into tmp/uiux/registry-preview.sqlite3.
- Runtime: tmp/uiux/runtime. Write-once stores (evidence, ocr-images, data-completion)
  are hard-linked; caches and review stores are copied; uploads/backups/logs start empty.
- Login: the RK password is reset in the copy only and written to tmp/uiux/preview-login.json.

Usage: .venv/Scripts/python.exe scripts/workbench/prepare_preview.py [--keep-db]
"""
import argparse
import json
import os
import secrets
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'runtime' / 'registry'
PREVIEW = ROOT / 'tmp' / 'uiux'
RUNTIME = PREVIEW / 'runtime'
LINKED = ['evidence', 'ocr-images', 'data-completion', 'data-completion-continued']
COPIED = ['analysis-vectors', 'quotation-search', 'price-candidates', 'price-review-batch',
          'model-provider', 'machine-price-catalog', 'v9-human-review']


def link_tree(source, target):
    for path in source.rglob('*'):
        destination = target / path.relative_to(source)
        if path.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.link(path, destination)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--keep-db', action='store_true', help='reuse the existing preview database copy')
    args = parser.parse_args()
    RUNTIME.mkdir(parents=True, exist_ok=True)
    for name in LINKED:
        if (SOURCE / name).is_dir():
            link_tree(SOURCE / name, RUNTIME / name)
    for name in COPIED:
        if (SOURCE / name).is_dir() and not (RUNTIME / name).exists():
            shutil.copytree(SOURCE / name, RUNTIME / name)
    for name in ('operations', 'backups'):
        (RUNTIME / name).mkdir(exist_ok=True)
    database = PREVIEW / 'registry-preview.sqlite3'
    if not args.keep_db or not database.exists():
        source = sqlite3.connect((SOURCE / 'registry.sqlite3').resolve().as_uri() + '?mode=ro', uri=True)
        target = sqlite3.connect(database)
        try:
            source.backup(target)
        finally:
            target.close(); source.close()
    sys.path.insert(0, str(ROOT))
    os.environ['WORKBENCH_MODE'] = 'registry'
    os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_ui_preview'
    import django
    django.setup()
    from django.contrib.auth.models import User
    password = secrets.token_urlsafe(12)
    user = User.objects.get(username='RK')
    user.set_password(password)
    user.save(update_fields=['password'])
    (PREVIEW / 'preview-login.json').write_text(json.dumps(
        {'url': 'http://127.0.0.1:8899/', 'username': 'RK', 'password': password,
         'note': 'preview database copy only; the 8876 registry password is unchanged'},
        ensure_ascii=False, indent=2), encoding='utf-8')
    print('Preview ready: http://127.0.0.1:8899/  (login in tmp/uiux/preview-login.json)')


if __name__ == '__main__':
    main()

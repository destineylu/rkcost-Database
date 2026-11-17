"""Explicit operations on NAS copy only; never seed or approve business data."""
import os
import sys
import json
import secrets
import sqlite3
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_nas_business')

def setup():
    import django
    django.setup()

def initialize():
    setup()
    from django.contrib.auth import get_user_model
    from django.contrib.sessions.models import Session
    from django.contrib.auth.hashers import make_password
    from django.db import transaction
    marker = Path('/data/database/INITIALIZED')
    if marker.exists():
        raise SystemExit('Already initialized; refusing to reset users')
    password = secrets.token_urlsafe(24)
    target = Path('/data/database/initial-login.txt')
    with target.open('x', encoding='utf-8') as f:
        f.write('username=nas-admin\npassword=' + password + '\n')
    target.chmod(0o600)
    with transaction.atomic():
        User = get_user_model()
        # Historical account IDs, grants and audit links stay intact; credentials are not reused.
        User.objects.all().update(is_active=False, password=make_password(None))
        Session.objects.all().delete()
        User.objects.create_superuser('nas-admin', password=password)
    marker.write_text('Independent NAS copy initialized\n')
    marker.chmod(0o600)
    print('Independent nas-admin created; private credential file only')

def serve():
    setup()
    import logging
    from waitress import serve as run
    from django.core.wsgi import get_wsgi_application
    logging.basicConfig(level=logging.INFO)
    run(get_wsgi_application(), host='0.0.0.0', port=8080, threads=4, connection_limit=100,
        channel_timeout=180, max_request_body_size=64*1024*1024, clear_untrusted_proxy_headers=True,
        trusted_proxy='*', trusted_proxy_headers={'x-forwarded-proto'})

def backup():
    from datetime import datetime, timezone
    source = Path('/data/database/registry.sqlite3')
    destination = Path('/backups') / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.sqlite3')
    with sqlite3.connect(source.as_uri()+'?mode=ro', uri=True) as src, sqlite3.connect(destination) as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not dst.execute('PRAGMA foreign_key_check').fetchall()
    destination.chmod(0o600)
    print(destination)

if __name__ == '__main__':
    {'serve': serve, 'initialize': initialize, 'backup': backup}[sys.argv[1]]()

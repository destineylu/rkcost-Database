"""Prepare and verify the NAS owner trial release, without replacing live services."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess

ROOT = Path('/volume1/docker/rongke-workbench')
STAGE = ROOT / 'owner-trial-20261118'
RECEIPT = STAGE / 'owner-trial-receipt.json'
WEB = 'rongke-business-web-1'
TRIAL_WEB = 'rongke-owner-trial-web-20261118'
TRIAL = 'rongke-business:owner-trial-20261118'
CURRENT = 'rongke-business:cloudflare-login-only-2858ef7'
TRIAL_ID = 'sha256:f55ee0785e1a838670620d113a9c039a92a2a6f1a4b595ddcaf9999fd5774c22'
CURRENT_ID = 'sha256:0ded4b11d638d69935cf9ce4f9595ebd5ef0d38f31160552692ec4dd8f19d5b1'
COMPOSE = ('compose.nas-business.yml', 'compose.nas-cloudflare.yml', 'compose.nas-office.yml')
RETAINED = ('rongke-business-office-1', 'rongke-business-proxy-1',
            'rongke-business-embedding-1', 'cost-cloudflared')
DATABASE = ROOT / 'data/database/registry.sqlite3'
PLANNED = STAGE / 'planned-compose.nas-office.yml'


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def inspect(kind, name, field):
    return command('docker', kind, 'inspect', '--format', '{{' + field + '}}', name)


def manifest():
    return {name: sha(ROOT / name) for name in COMPOSE}


def retained():
    return {name: inspect('container', name, '.Id') for name in RETAINED}


def database_backup(destination):
    # SQLite backup captures a consistent snapshot including committed WAL data.
    destination.touch(mode=0o600, exist_ok=False)
    with sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True) as source:
        with sqlite3.connect(destination) as target:
            source.backup(target)
            require(target.execute('PRAGMA integrity_check').fetchall() == [('ok',)],
                    'Backup failed SQLite integrity_check')
            require(target.execute('PRAGMA foreign_key_check').fetchone() is None,
                    'Backup failed SQLite foreign_key_check')
    return sha(destination)


def runtime_preflight():
    require(inspect('container', WEB, '.Image') == CURRENT_ID, 'Live image drift')
    require(inspect('container', WEB, '.State.Health.Status') == 'healthy', 'Live Web is unhealthy')
    require(inspect('image', CURRENT, '.Id') == CURRENT_ID, 'Rollback image drift')
    require(inspect('image', TRIAL, '.Id') == TRIAL_ID, 'Candidate image drift')
    require(inspect('container', TRIAL_WEB, '.Image') == TRIAL_ID, 'Isolated Web differs from candidate')


def configuration(office):
    raw = command('docker', 'compose', '--project-directory', str(ROOT), '-p', 'rongke-business',
                  '-f', str(ROOT / COMPOSE[0]), '-f', str(ROOT / COMPOSE[1]),
                  '-f', str(office), 'config', '--format', 'json')
    return json.loads(raw)


def compare_configurations():
    current = configuration(ROOT / COMPOSE[-1])
    proposed = configuration(PLANNED)
    for config, tag in ((current, CURRENT), (proposed, TRIAL)):
        web = config['services']['web']
        require(web.pop('image') == tag, 'Unexpected Web image in resolved Compose')
        web.pop('build')
    require(current == proposed, 'Compose changed beyond Web image and build provenance')


def prepare():
    runtime_preflight()
    require(not RECEIPT.exists(), 'A release receipt already exists')
    hashes = manifest()
    running = retained()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = STAGE / ('rollback-' + stamp)
    backup.mkdir(mode=0o700)
    for name in COMPOSE:
        shutil.copy2(ROOT / name, backup / name)
    text = (backup / COMPOSE[-1]).read_text()
    replacement = (f'  web:\n    image: {TRIAL}\n    build:\n'
                   f'      context: {STAGE / "source"}\n'
                   '      dockerfile: Dockerfile.owner-trial\n')
    planned, count = re.subn(
        r'^  web:\n    image: [^\n]+\n    build:\n      context: [^\n]+\n      dockerfile: [^\n]+\n',
        replacement, text, flags=re.M,
    )
    require(count == 1, 'Could not identify the Web image and build block')
    PLANNED.write_text(planned)
    compare_configurations()
    backup_sha = database_backup(backup / 'registry.sqlite3')
    require(hashes == manifest() and running == retained(), 'Live release drifted during preparation')
    data = {
        'prepared_utc': stamp, 'candidate_image': TRIAL_ID, 'rollback_image': CURRENT_ID,
        'backup': str(backup), 'database_backup_sha256': backup_sha,
        'compose_hashes': hashes, 'planned_compose_sha256': sha(PLANNED),
        'retained_container_ids': running, 'database_migrations': False,
        'online_replacement_performed': False,
    }
    RECEIPT.touch(mode=0o600, exist_ok=False)
    RECEIPT.write_text(json.dumps(data, indent=2) + '\n')
    verify()


def verify():
    runtime_preflight()
    data = json.loads(RECEIPT.read_text())
    require(data['compose_hashes'] == manifest(), 'Live Compose drift')
    require(data['retained_container_ids'] == retained(), 'Retained container drift')
    require(data['planned_compose_sha256'] == sha(PLANNED), 'Planned Compose drift')
    backup = Path(data['backup'])
    for name in COMPOSE:
        require(data['compose_hashes'][name] == sha(backup / name), f'Rollback Compose drift: {name}')
    require(data['database_backup_sha256'] == sha(backup / 'registry.sqlite3'), 'Backup hash drift')
    compare_configurations()
    print(json.dumps({'preflight': 'PASS', **data}, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'verify'], default='verify', nargs='?')
    action = parser.parse_args().action
    if action == 'prepare':
        prepare()
    else:
        verify()

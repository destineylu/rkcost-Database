"""Prepare a new disposable NAS candidate; never stop/replace any live service."""
import json
from pathlib import Path
import shutil
import secrets
import sqlite3
import subprocess

ROOT = Path('/volume1/docker/rongke-workbench')
STAGE = ROOT/'functional-parity-prep-20261117'

def run(*args):
    return subprocess.run(args, check=True, text=True)

def main():
    if STAGE.exists():
        raise SystemExit('Fresh stage required; refusing to overwrite')
    STAGE.mkdir(mode=0o700)
    live = subprocess.check_output(['docker','inspect','--format','{{.Image}}','rongke-business-web-1'],text=True).strip()
    (STAGE/'baseline.json').write_text(json.dumps({'live_web_image':live,'database_migrations':False}))
    (STAGE/'data/database').mkdir(parents=True)
    with sqlite3.connect((ROOT/'data/database/registry.sqlite3').as_uri()+'?mode=ro', uri=True) as src:
        with sqlite3.connect(STAGE/'data/database/registry.sqlite3') as dst:
            src.backup(dst)
            assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            assert not dst.execute('PRAGMA foreign_key_check').fetchall()
    shutil.copytree(ROOT/'data/runtime', STAGE/'data/runtime')
    shutil.copytree(ROOT/'config', STAGE/'config')
    key=STAGE/'config/session.key'
    key.write_text(secrets.token_urlsafe(64))
    key.chmod(0o600)
    (STAGE/'data/NAS_BUSINESS_COPY').write_text('Disposable functional parity audit copy')
    for name in ('logs','jobs','evidence','source'):
        (STAGE/name).mkdir()
    (STAGE/'Dockerfile').write_text('FROM '+live+'\nCOPY backend /app/backend\nCOPY scripts /app/scripts\n')
    print('Fresh SQLite backup and private runtime/config copy ready; live services retained')

if __name__ == '__main__':
    main()

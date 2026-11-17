"""Prepared Office rollout. Deploy only after the user's explicit live-deployment approval.

No database, credentials, Access policy, proxy config or source documents are changed.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import time

ROOT=Path('/volume1/docker/rongke-workbench')
SOURCE=Path(__file__).resolve().parents[2]
RECEIPT=ROOT/'office-path-prep-20261117/deployment-receipt.json'
BASE=['docker','compose','-f',str(ROOT/'compose.nas-business.yml'),'-f',str(ROOT/'compose.nas-cloudflare.yml')]
OFFICE=BASE+['-f',str(ROOT/'compose.nas-office.yml')]

def image(name):
    return subprocess.check_output(['docker','inspect','--format','{{.Image}}',name],text=True).strip()

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def prepare():
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup=ROOT/'office-path-prep-20261117'/('rollback-'+stamp)
    backup.mkdir(mode=0o700)
    files=['compose.nas-business.yml','compose.nas-cloudflare.yml','app/scripts/deployment/nas_ops.py']
    for name in files:
        dst=backup/name;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(ROOT/name,dst)
    data={'prepared_at':stamp,'backup':str(backup),'old_web_image':image('rongke-business-web-1'),
          'old_proxy_image':image('rongke-business-proxy-1'),'old_embedding_image':image('rongke-business-embedding-1'),
          'compose_hashes':{n:digest(ROOT/n) for n in files[:2]},'database_changes':False}
    RECEIPT.write_text(json.dumps(data,indent=2));RECEIPT.chmod(0o600)
    print('Deployment snapshot prepared; no running service changed')

def rollback():
    receipt=json.loads(RECEIPT.read_text())
    override=Path(receipt['backup'])/'rollback-image.yml'
    override.write_text('services:\n  web:\n    image: '+receipt['old_web_image']+'\n')
    subprocess.run(BASE+['-f',str(override),'up','-d','--no-build','--no-deps','web'],cwd=ROOT,check=True)
    if (ROOT/'compose.nas-office.yml').exists():
        subprocess.run(OFFICE+['stop','office'],cwd=ROOT,check=True)
    shutil.copy2(Path(receipt['backup'])/'app/scripts/deployment/nas_ops.py',ROOT/'app/scripts/deployment/nas_ops.py')
    (ROOT/'config/office-preview-installed').unlink(missing_ok=True)
    print('Old web image restored; Office worker stopped; no database or originals restored/deleted')

def deploy(authorized):
    if (SOURCE/'SUPERSEDED_BY_OFFICE_PATH').exists():
        raise SystemExit('This Office-only candidate is superseded; use the reviewed combined Office/path release')
    if not authorized:raise SystemExit('Live deployment requires explicit user approval and --authorized')
    receipt=json.loads(RECEIPT.read_text())
    assert image('rongke-business-web-1')==receipt['old_web_image'],'Live image changed; prepare a fresh snapshot'
    for name,sha in receipt['compose_hashes'].items():assert digest(ROOT/name)==sha,'Compose changed since preparation'
    release=ROOT/'office-preview-release/app'
    if release.exists():raise SystemExit('Office release directory already exists; review before replacing')
    release.mkdir(parents=True,mode=0o700)
    for name in ['backend','scripts']:
        shutil.copytree(SOURCE/name,release/name,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    for name in ['Dockerfile.office-preview','Dockerfile.nas-office-web','manage.py']:
        shutil.copy2(SOURCE/name,release/name)
    shutil.copy2(SOURCE/'compose.nas-office.yml',ROOT/'compose.nas-office.yml')
    (ROOT/'data/office-preview').mkdir(mode=0o700,exist_ok=True)
    try:
        subprocess.run(OFFICE+['up','-d','--no-build','--no-deps','web','office'],cwd=ROOT,check=True)
        deadline=time.monotonic()+150
        while True:
            states=[subprocess.check_output(['docker','inspect','--format','{{.State.Health.Status}}',name],text=True).strip()
                    for name in ['rongke-business-web-1','rongke-business-office-1']]
            if states==['healthy','healthy']:break
            if time.monotonic()>deadline:raise RuntimeError('Deployment health deadline exceeded')
            time.sleep(2)
        assert image('rongke-business-proxy-1')==receipt['old_proxy_image']
        assert image('rongke-business-embedding-1')==receipt['old_embedding_image']
        shutil.copy2(SOURCE/'scripts/deployment/nas_ops.py',ROOT/'app/scripts/deployment/nas_ops.py')
        (ROOT/'config/office-preview-installed').write_text('Office preview enabled; no database migration\n')
        print('Office deployment healthy; proxy/embedding images retained; run entry and permission regressions')
    except Exception:
        rollback();raise

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','deploy','rollback']);p.add_argument('--authorized',action='store_true')
    args=p.parse_args()
    if args.action=='prepare':prepare()
    elif args.action=='deploy':deploy(args.authorized)
    else:rollback()

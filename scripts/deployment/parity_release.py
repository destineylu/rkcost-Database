"""Prepare rollback receipts without disruption. Live actions require explicit approval.

prepare is read-only against live state. deploy/rollback must only be invoked
after the user authorizes the concrete online replacement.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time

ROOT=Path('/volume1/docker/rongke-workbench')
STAGE=ROOT/'functional-parity-prep-20261117'
RECEIPT=STAGE/'release-receipt.json'
TAG='rongke-business:functional-parity-20261117'
WEB='rongke-parity-web-20261117'
KNOWN_GAP_TESTS=6
BASE=['docker','compose','-f',str(ROOT/'compose.nas-business.yml'),'-f',str(ROOT/'compose.nas-cloudflare.yml'),'-f',str(ROOT/'compose.nas-office.yml')]

def image(name):
    record=json.loads(subprocess.check_output(['docker','inspect',name],text=True))[0]
    return record.get('Image') or record['Id']

def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def run(*args):
    subprocess.run(args,cwd=ROOT,check=True)

def prepare():
    if RECEIPT.exists():raise SystemExit('Receipt exists; do not overwrite a reviewed rollback point')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup=STAGE/('rollback-'+stamp);backup.mkdir(mode=0o700)
    names=['compose.nas-business.yml','compose.nas-cloudflare.yml','compose.nas-office.yml']
    for name in names:shutil.copy2(ROOT/name,backup/name)
    with sqlite3.connect((ROOT/'data/database/registry.sqlite3').as_uri()+'?mode=ro',uri=True) as src:
        with sqlite3.connect(backup/'registry.sqlite3') as dst:
            src.backup(dst)
            assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            assert not dst.execute('PRAGMA foreign_key_check').fetchall()
    (backup/'registry.sqlite3').chmod(0o600)
    old=image('rongke-business-web-1')
    (STAGE/'source/Dockerfile.nas-parity').write_text('FROM '+old+'\nCOPY backend /app/backend\nCOPY scripts /app/scripts\n')
    text=(ROOT/'compose.nas-office.yml').read_text()
    start,end=text.index('  web:\n'),text.index('  office:\n')
    replacement=('  web:\n    image: '+TAG+'\n    build:\n      context: '+str(STAGE/'source')+
        '\n      dockerfile: Dockerfile.nas-parity\n    environment:\n      OFFICE_PREVIEW_ROOT: /office-jobs\n'+
        '    volumes:\n      - ./data/office-preview:/office-jobs\n')
    planned=STAGE/'planned-compose.nas-office.yml';planned.write_text(text[:start]+replacement+text[end:])
    data={'prepared_utc':stamp,'backup':str(backup),'old_web_image':old,'candidate_image':image(WEB),
        'candidate_tag':TAG,'database_backup_sha256':sha(backup/'registry.sqlite3'),
        'compose_hashes':{n:sha(ROOT/n) for n in names},'planned_compose_sha256':sha(planned),
        'retained_containers':{n:image(n) for n in ['rongke-business-office-1','rongke-business-proxy-1','rongke-business-embedding-1','cost-cloudflared']},
        'database_migrations':False,'known_gap_tests':KNOWN_GAP_TESTS,'full_functional_parity_accepted':False}
    RECEIPT.write_text(json.dumps(data,indent=2));RECEIPT.chmod(0o600)
    print('Prepared consistent backup, pinned image receipt and planned Compose; live services unchanged')

def rollback(authorized):
    if not authorized:raise SystemExit('Explicit user approval is required for online rollback')
    data=json.loads(RECEIPT.read_text());backup=Path(data['backup'])
    if image('rongke-business-web-1') not in (data['old_web_image'],data['candidate_image']):
        raise SystemExit('Another release changed live web; stop and review')
    shutil.copy2(backup/'compose.nas-office.yml',ROOT/'compose.nas-office.yml')
    override=backup/'rollback-image.yml'
    override.write_text('services:\n  web:\n    image: '+data['old_web_image']+'\n')
    run(*BASE,'-f',str(override),'up','-d','--no-build','--no-deps','web')
    print('Restored prior Web image/config; latest database, originals and Office retained')

def deploy(authorized):
    if not authorized:raise SystemExit('Explicit user approval is required for online deployment')
    data=json.loads(RECEIPT.read_text())
    assert image('rongke-business-web-1')==data['old_web_image'],'Live release changed'
    assert image(TAG)==data['candidate_image'],'Candidate tag changed'
    for name,value in data['compose_hashes'].items():assert sha(ROOT/name)==value,'Compose changed: '+name
    planned=STAGE/'planned-compose.nas-office.yml'
    assert sha(planned)==data['planned_compose_sha256']
    shutil.copy2(planned,ROOT/'compose.nas-office.yml')
    try:
        run(*BASE,'up','-d','--no-build','--no-deps','web')
        deadline=time.monotonic()+120
        while subprocess.check_output(['docker','inspect','--format','{{.State.Health.Status}}','rongke-business-web-1'],text=True).strip()!='healthy':
            if time.monotonic()>deadline:raise RuntimeError('Candidate health deadline exceeded')
            time.sleep(2)
        for name,value in data['retained_containers'].items():assert image(name)==value,name
    except Exception:
        rollback(True);raise
    print('Web replaced; run authenticated role/document/business acceptance immediately. Check the reviewed acceptance report for remaining limitations.')

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','deploy','rollback']);p.add_argument('--authorized',action='store_true')
    a=p.parse_args()
    if a.action=='prepare':prepare()
    elif a.action=='deploy':deploy(a.authorized)
    else:rollback(a.authorized)

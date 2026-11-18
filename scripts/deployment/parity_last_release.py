"""Pinned final release entrypoint; default preflight is read-only.

Never invoke deploy/rollback without explicit user approval. This wrapper keeps
all release operations on the final receipt, rather than the earlier candidate.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sqlite3

ROOT=Path('/volume1/docker/rongke-workbench')
STAGE=ROOT/'functional-parity-last-20261118-r2'
spec=importlib.util.spec_from_file_location('final_release_impl',STAGE/'source/scripts/deployment/parity_release.py')
impl=importlib.util.module_from_spec(spec);spec.loader.exec_module(impl)
impl.STAGE=STAGE;impl.RECEIPT=STAGE/'release-receipt.json';impl.TAG='rongke-business:parity-last-20261118-r2'
impl.WEB='rongke-parity-last-web-20261118-r2';impl.KNOWN_GAP_TESTS=0


def preflight():
    data=json.loads(impl.RECEIPT.read_text())
    assert data['database_migrations'] is False
    assert impl.image('rongke-business-web-1')==data['old_web_image'],'Live release changed'
    assert impl.image(impl.TAG)==data['candidate_image'],'Candidate tag changed'
    assert impl.image(impl.WEB)==data['candidate_image'],'Candidate container differs'
    for name,value in data['compose_hashes'].items():assert impl.sha(ROOT/name)==value,'Compose changed: '+name
    for name,value in data['retained_containers'].items():assert impl.image(name)==value,'Service changed: '+name
    assert impl.sha(STAGE/'planned-compose.nas-office.yml')==data['planned_compose_sha256']
    assert impl.sha(Path(data['backup'])/'registry.sqlite3')==data['database_backup_sha256']
    with sqlite3.connect((ROOT/'data/database/registry.sqlite3').as_uri()+'?mode=ro',uri=True) as db:
        assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
    print(json.dumps({'preflight':'PASS','candidate_image':data['candidate_image'],'online_replacement_performed':False,
        'full_functional_parity_accepted':data['full_functional_parity_accepted'],'limitations_require_decision':True}))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['preflight','deploy','rollback'])
    parser.add_argument('--authorized',action='store_true')
    parser.add_argument('--accept-listed-limitations',action='store_true')
    args=parser.parse_args()
    if args.action=='preflight':preflight()
    elif args.action=='deploy':
        if not args.authorized or not args.accept_listed_limitations:
            raise SystemExit('Explicit online approval and acceptance of reviewed limitations are required')
        preflight();impl.deploy(True)
    else:impl.rollback(args.authorized)

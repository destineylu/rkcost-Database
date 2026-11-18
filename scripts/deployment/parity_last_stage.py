"""Fresh final candidate; previous audit artifacts and live services stay intact."""
import argparse
import importlib.util
from pathlib import Path
import shutil
import subprocess
import json

ROOT=Path('/volume1/docker/rongke-workbench')
OLD=ROOT/'functional-parity-prep-20261117'
STAGE=ROOT/'functional-parity-last-20261118-r2'
IMAGE='rongke-business:parity-last-20261118-r2'
WEB='rongke-parity-last-web-20261118-r2'
OFFICE='rongke-parity-last-office-20261118-r2'

def module(name,base):
    spec=importlib.util.spec_from_file_location(name,base/'source/scripts/deployment'/ (name+'.py'))
    obj=importlib.util.module_from_spec(spec);spec.loader.exec_module(obj);return obj

def prepare():
    obj=module('parity_prepare',OLD);obj.STAGE=STAGE;obj.main()
    shutil.copytree(OLD/'test-fixtures',STAGE/'test-fixtures')

def start():
    obj=module('parity_candidate',STAGE)
    obj.STAGE=STAGE;obj.IMAGE=IMAGE;obj.WEB=WEB;obj.OFFICE=OFFICE;obj.NETWORK='rongke-parity-last-20261118-r2'
    obj.start()
    text=(STAGE/'source/scripts/deployment/parity_test_candidate.py').read_text()
    text=text.replace(str(OLD),str(STAGE)).replace('rongke-business:functional-parity-20261117',IMAGE).replace('rongke-parity-tests-20261117','rongke-parity-last-tests-20261118-r2')
    (STAGE/'test-candidate.py').write_text(text)
    relay=(OLD/'data/runtime/parity-evidence/http-bridge.py').read_text()
    target=STAGE/'data/runtime/parity-evidence'
    target.mkdir(exist_ok=True);(target/'http-bridge.py').write_text(relay)

def rebuild():
    # Refuse any target without the expected private database mount.
    for name in (WEB,OFFICE):
        info=json.loads(subprocess.check_output(['docker','inspect',name],text=True))[0]
        assert any(m['Source'].startswith(str(STAGE)+'/') for m in info['Mounts'])
        subprocess.run(['docker','stop',name],check=True)
        subprocess.run(['docker','rm',name],check=True)
    subprocess.run(['docker','network','rm','rongke-parity-last-20261118-r2'],check=True)
    start()


def recovery():
    obj=module('parity_recovery_drill',STAGE)
    obj.STAGE=STAGE;obj.WEB=WEB;obj.DB=STAGE/'data/database/registry.sqlite3';obj.DRILL=STAGE/'recovery-drill'
    # health/wait_health capture the original WEB default; explicitly rebind it.
    obj.health.__defaults__=(WEB,);obj.wait_health.__defaults__=(WEB,)
    obj.main()


def release():
    obj=module('parity_release',STAGE)
    obj.STAGE=STAGE;obj.RECEIPT=STAGE/'release-receipt.json';obj.TAG=IMAGE;obj.WEB=WEB;obj.KNOWN_GAP_TESTS=0
    obj.prepare()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['prepare','start','rebuild','recovery','release'])
    {'prepare':prepare,'start':start,'rebuild':rebuild,'recovery':recovery,'release':release}[parser.parse_args().action]()

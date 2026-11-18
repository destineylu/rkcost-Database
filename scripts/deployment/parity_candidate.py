"""Build/start the disposable candidate; all mutable mounts belong to STAGE."""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path('/volume1/docker/rongke-workbench')
STAGE = ROOT/'functional-parity-prep-20261117'
IMAGE = 'rongke-business:functional-parity-20261117'
WEB = 'rongke-parity-web-20261117'
OFFICE = 'rongke-parity-office-20261117'
NETWORK = 'rongke-parity-20261117'

def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, **kwargs)

def start():
    if not (STAGE/'baseline.json').is_file():
        raise SystemExit('Prepare fresh disposable data first')
    # Test code/fixtures are mounted read-only in the test runner, never shipped
    # through the production build's deny-by-default .dockerignore.
    recipe=STAGE/'Dockerfile'
    recipe.write_text(recipe.read_text().replace('COPY tests /app/tests\n',''))
    run('docker','build','-t',IMAGE,'-f',str(STAGE/'Dockerfile'),str(STAGE/'source'))
    run('docker','network','create','--internal',NETWORK)
    volumes = [
        (STAGE/'data/NAS_BUSINESS_COPY','/data/NAS_BUSINESS_COPY','ro'),
        (STAGE/'data/database','/data/database','rw'), (STAGE/'data/runtime','/data/runtime','rw'),
        (ROOT/'originals','/originals','ro'), (STAGE/'config','/config','ro'),
        (STAGE/'logs','/logs','rw'), (STAGE/'jobs','/office-jobs','rw')]
    command = ['docker','run','-d','--name',WEB,'--network',NETWORK,'--user','1000:10',
        '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','4g','--pids-limit','192',
        '--tmpfs','/tmp:rw,nosuid,noexec,size=256m,uid=1000,gid=10',
        '-e','DJANGO_SETTINGS_MODULE=backend.settings_nas_business','-e','OFFICE_PREVIEW_ROOT=/office-jobs']
    for src,dst,mode in volumes:
        command += ['-v',str(src)+':'+dst+':'+mode]
    run(*command,IMAGE,'python','scripts/deployment/nas_business.py','serve')
    run('docker','run','-d','--name',OFFICE,'--network','none','--user','1000:10','--init',
        '--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--cpus','2','--memory','2g',
        '--pids-limit','128','--tmpfs','/tmp:rw,nosuid,noexec,size=768m,uid=1000,gid=10',
        '-v',str(STAGE/'jobs')+':/jobs','rongke-office:20261117-v1')
    current=subprocess.check_output(['docker','inspect','--format','{{.Image}}','rongke-business-web-1'],text=True).strip()
    assert current == json.loads((STAGE/'baseline.json').read_text())['live_web_image']
    print('Candidate built; loopback only, internal network, private DB/runtime, read-only originals; live image unchanged')

if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action', choices=['start'])
    parser.parse_args()
    start()

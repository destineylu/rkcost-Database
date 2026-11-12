"""Read-only Compose package validation; never starts a container."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
compose = ROOT / 'compose.nas-demo.yml'
dockerfile = (ROOT / 'Dockerfile.nas-demo').read_text(encoding='utf8')
ignore = (ROOT / '.dockerignore').read_text(encoding='utf8').splitlines()
required_ignore = {'runtime/', 'data/', 'tmp/', 'vendor/', '.env*', '*.key', '*.sqlite3*',
                   '融科/', '.venv/', '**/__pycache__/', '**/*.sqlite3*'}
required_allowed = {'!backend/', '!backend/**', '!manage.py', '!requirements.txt',
                    '!scripts/ingest_native_reorganized_excel.py',
                    '!scripts/deployment/nas_demo.py', '!Dockerfile.nas-demo'}
if not ignore or ignore[2] != '*' or not required_ignore.issubset(set(ignore)) or not required_allowed.issubset(set(ignore)):
    raise SystemExit('Build context must be deny-by-default with only application source allowed')
if 'USER 10001:10001' not in dockerfile or 'RONGKE_NAS_DEMO_ONLY=1' not in dockerfile:
    raise SystemExit('Container must be rootless and demo-only')
command = ['docker', 'compose', '-f', str(compose), 'config', '--format', 'json']
try:
    result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=30)
except (subprocess.SubprocessError, FileNotFoundError) as error:
    raise SystemExit('Compose CLI unavailable: ' + type(error).__name__)
config = json.loads(result.stdout)
service = config['services']['rongke-demo']
for port in service.get('ports', []):
    if port['host_ip'] not in ('127.0.0.1', '::1'):
        raise SystemExit('Container must bind only to host loopback')
if service.get('environment', {}).get('RONGKE_NAS_DEMO_ONLY') != '1':
    raise SystemExit('Demo marker not set')
if not service.get('read_only') or not service.get('security_opt'):
    raise SystemExit('Missing read-only filesystem or security options')
mounts = service.get('volumes', [])
if len(mounts) != 1 or mounts[0]['type'] != 'volume' or mounts[0]['target'] != '/data':
    raise SystemExit('Only a private named Docker volume may be mounted')
print(json.dumps({'compose_validated': True, 'bound_host': service['ports'][0]['host_ip'],
                  'host_port': service['ports'][0]['published'], 'data': 'named volume',
                  'privileged': False, 'image_executed': False}, ensure_ascii=False))

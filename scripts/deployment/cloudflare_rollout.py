"""Install or roll back origin support only. No DNS, tunnel start, business migration or public enable."""
import json
import shutil
import sqlite3
import subprocess
import urllib.request
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path('/volume1/docker/rongke-workbench')
PREP=ROOT/'cloudflared'
BASE=['docker','compose','-f',str(ROOT/'compose.nas-business.yml')]
ACTIVE=BASE+['-f',str(ROOT/'compose.nas-cloudflare.yml')]

def run(args):
    subprocess.run(args,cwd=ROOT,check=True)

def snapshot():
    directory=PREP/('rollback-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    directory.mkdir(mode=0o700)
    for name in ['Caddyfile','cloudflare-access.json','cloudflare-origin-installed']:
        path=ROOT/'config'/name
        if path.exists():shutil.copy2(path,directory/name)
    source=ROOT/'data/database/registry.sqlite3'
    with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(directory/'registry.sqlite3') as dst:
        src.backup(dst)
        assert dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    metadata={'created_at':datetime.now(timezone.utc).isoformat(),'prior_image':subprocess.check_output(
        ['docker','inspect','rongke-business-web-1','--format','{{.Image}}'],text=True).strip(),
        'prior_access_config_exists':(ROOT/'config/cloudflare-access.json').exists(),
        'business_database_restore_allowed':False}
    (directory/'receipt.json').write_text(json.dumps(metadata,indent=2))
    (PREP/'last-origin-rollback.txt').write_text(str(directory))
    for p in directory.iterdir():p.chmod(0o600)
    return directory

def install():
    isolation=json.loads((PREP/'acceptance-20261117/logs/cloudflare-isolation.json').read_text())
    if isolation.get('all_passed') is not True or isolation.get('simulated_access_only') is not True:
        raise SystemExit('Passing isolated origin receipt required')
    candidate=PREP/'candidate'
    # Read-only schema check against existing registry. Never run migrate without --check.
    run(BASE+['run','--rm','--no-deps','-v',str(candidate/'backend/workbench/cloudflare_access.py')+':/app/backend/workbench/cloudflare_access.py:ro',
              'web','python','manage.py','migrate','--check'])
    previous=snapshot()
    access_config={'enabled':False,'issuer':'https://nexus-vscode.cloudflareaccess.com',
        'audience':'b948002a6d39b74f16355ec2d31ad72954c9c034a8b8103c6b608cec504fb015',
        'allowed_emails':['gordonparker753@gmail.com']}
    (ROOT/'config/cloudflare-access.json').write_text(json.dumps(access_config,indent=2))
    (ROOT/'config/cloudflare-access.json').chmod(0o600)
    shutil.copy2(candidate/'compose.nas-cloudflare.yml',ROOT/'compose.nas-cloudflare.yml')
    shutil.copy2(candidate/'scripts/deployment/Caddyfile.nas-business',ROOT/'config/Caddyfile')
    run(['docker','exec','rongke-business-proxy-1','caddy','validate','--config','/etc/caddy/Caddyfile'])
    run(ACTIVE+['up','-d','--no-build','--no-deps','web'])
    # Wait for real health; dependency-aware proxy start then restarts to read its file (admin API is disabled).
    run(ACTIVE+['up','-d','--no-build','proxy'])
    run(ACTIVE+['restart','proxy'])
    (ROOT/'config/cloudflare-origin-installed').write_text('Public origin support installed; public gate remains disabled\n')
    (ROOT/'config/cloudflare-origin-installed').chmod(0o600)
    # Keep future host maintenance on this active image; no original DB or credentials overwritten.
    for name in ['nas_ops.py','cloudflare_ops.py','cloudflare_rollout.py']:
        source=candidate/'scripts/deployment'/name
        if source.exists():shutil.copy2(source,ROOT/'app/scripts/deployment'/name)
    # Preserve the same tested source for later maintenance builds, rather than an overlay pointing at stale source.
    for relative in ['Dockerfile.nas-cloudflare','Dockerfile.nas-business','requirements-nas-cloudflare.txt','.dockerignore',
                     'backend/settings_nas_business.py','backend/workbench/nas_middleware.py','backend/workbench/cloudflare_access.py',
                     'scripts/deployment/Caddyfile.nas-business']:
        shutil.copy2(candidate/relative,ROOT/'app'/relative)
    print('Origin compatibility installed, public gate disabled; rollback receipt:',previous)

def rollback():
    directory=Path((PREP/'last-origin-rollback.txt').read_text().strip()).resolve()
    if not directory.is_relative_to(PREP) or not (directory/'receipt.json').is_file():raise SystemExit('Invalid rollback receipt')
    if (PREP/'compose.yml').exists():
        run(['docker','compose','-f',str(PREP/'compose.yml'),'stop'])
    # Restore only application/config. Deliberately never restore the business database backup.
    shutil.copy2(directory/'Caddyfile',ROOT/'config/Caddyfile')
    old=json.loads((directory/'receipt.json').read_text())
    safe={'enabled':False,'issuer':'https://nexus-vscode.cloudflareaccess.com','audience':'b948002a6d39b74f16355ec2d31ad72954c9c034a8b8103c6b608cec504fb015','allowed_emails':[]}
    config=ROOT/'config/cloudflare-access.json'
    config.write_text(json.dumps(safe));config.chmod(0o600)
    override=directory/'rollback-compose.yml'
    override.write_text('services:\n  web:\n    image: '+old['prior_image']+'\n')
    run(BASE+['-f',str(override),'up','-d','--no-build','--no-deps','web'])
    run(BASE+['restart','proxy'])
    marker=ROOT/'config/cloudflare-origin-installed'
    if marker.exists():marker.rename(directory/'deactivated-origin-marker')
    print('Origin image/config rolled back; business database and all other tunnels untouched')

if __name__=='__main__':
    import sys
    if sys.argv[1]=='install':
        pointer=PREP/'last-origin-rollback.txt'
        before=pointer.read_text() if pointer.exists() else None
        try:install()
        except Exception:
            if pointer.exists() and pointer.read_text()!=before:
                rollback()
            raise
    else:
        {'rollback':rollback}[sys.argv[1]]()

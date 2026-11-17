"""NAS connector operations: file credentials, no token in argv/env/output, no DNS API."""
import argparse
import base64
import hashlib
import json
import os
import stat
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path('/volume1/docker/rongke-workbench/cloudflared')
TOKEN=ROOT/'private/tunnel.token'
TUNNEL='188847e5-c1b3-4be1-a9e8-9894082e9a8a'
ACCOUNT='674547cecca27cfcd8ccdbb9bb9eb660'
COMPOSE=['docker','compose','-f',str(ROOT/'compose.yml')]

def validate_token():
    if TOKEN.is_symlink() or not TOKEN.is_file() or stat.S_IMODE(TOKEN.stat().st_mode)!=0o600 or TOKEN.stat().st_uid!=os.getuid():
        raise SystemExit('Token must be an owned regular 0600 file; no content was printed')
    try:
        raw=TOKEN.read_bytes().strip()
        if not 40<len(raw)<8192 or any(chr(c).isspace() for c in raw):raise ValueError()
        payload=json.loads(base64.b64decode(raw+b'='*(-len(raw)%4),validate=True))
        if payload.get('t')!=TUNNEL or payload.get('a')!=ACCOUNT or not payload.get('s'):raise ValueError()
    except Exception:
        raise SystemExit('Token is empty/invalid or belongs to another tunnel; no content was printed') from None
    return hashlib.sha256(raw).hexdigest()

def receipt(name,value):
    p=ROOT/'private'/name
    p.write_text(json.dumps(value,indent=2))
    p.chmod(0o600)

def start():
    fingerprint=validate_token()
    try:
        rotation=json.loads((ROOT/'private/rotation-confirmed.json').read_text())
        clearance=json.loads((ROOT/'private/no-public-routes-verified.json').read_text())
        checked=datetime.fromisoformat(clearance['checked_at'])
        valid=(rotation['fingerprint']==fingerprint and clearance['tunnel']==TUNNEL and clearance['public_routes']==0
               and (datetime.now(timezone.utc)-checked).total_seconds()<1800)
    except Exception:valid=False
    if not valid:raise SystemExit('Fresh user-confirmed rotation and <30-minute no-public-routes review are required')
    subprocess.run(COMPOSE+['up','-d','--no-build'],cwd=ROOT,check=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['validate-token','confirm-rotation','record-no-public-routes','start','stop','status'])
    args=parser.parse_args()
    if args.action=='validate-token':validate_token();print('Token file structure/ownership/mode match the intended tunnel; content hidden')
    elif args.action=='confirm-rotation':
        receipt('rotation-confirmed.json',{'confirmed_at':datetime.now(timezone.utc).isoformat(),'fingerprint':validate_token(),
                                         'basis':'User explicitly confirmed dashboard rotation and protected NAS provision'})
        print('Rotation confirmation recorded; content hidden')
    elif args.action=='record-no-public-routes':
        receipt('no-public-routes-verified.json',{'checked_at':datetime.now(timezone.utc).isoformat(),'tunnel':TUNNEL,'public_routes':0})
        print('Read-only dashboard review recorded; no public route created')
    elif args.action=='start':start()
    elif args.action=='stop':subprocess.run(COMPOSE+['stop'],cwd=ROOT,check=True)
    elif args.action=='status':
        subprocess.run(COMPOSE+['ps'],cwd=ROOT,check=True)
        try:
            with urllib.request.urlopen('http://127.0.0.1:20241/ready',timeout=3) as r:print('Connector ready:',r.status)
        except Exception:print('Connector is not ready/running')

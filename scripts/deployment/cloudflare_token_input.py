"""User-operated interactive NAS credential entry. Never run with a token argument."""
import base64
import getpass
import json
import os
import sys
from pathlib import Path

if len(sys.argv)!=1 or not sys.stdin.isatty():
    raise SystemExit('Run without arguments in your own interactive NAS SSH terminal')
path=Path('/volume1/docker/rongke-workbench/cloudflared/private/tunnel.token')
if path.is_symlink():raise SystemExit('Refusing symbolic link')
value=getpass.getpass('New ROTATED costdata Tunnel Token (hidden): ').strip()
try:
    payload=json.loads(base64.b64decode(value+'='*(-len(value)%4),validate=True))
    assert payload.get('t')=='188847e5-c1b3-4be1-a9e8-9894082e9a8a'
    assert payload.get('a')=='674547cecca27cfcd8ccdbb9bb9eb660' and payload.get('s')
except Exception:
    raise SystemExit('Invalid token or wrong tunnel; file not changed, value hidden') from None
descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
with os.fdopen(descriptor,'w',encoding='ascii') as stream:
    os.fchmod(stream.fileno(),0o600)
    stream.write(value+'\n')
print('Protected token file saved; no connector started and no public route created')

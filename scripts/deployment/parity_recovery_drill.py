"""Inject failures ONLY into the explicitly named disposable candidate and its DB."""
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time

ROOT=Path('/volume1/docker/rongke-workbench')
STAGE=ROOT/'functional-parity-prep-20261117'
WEB='rongke-parity-web-20261117'
DB=STAGE/'data/database/registry.sqlite3'
DRILL=STAGE/'recovery-drill'
checks=[]
def run(*args):
    return subprocess.run(args,check=True,text=True,capture_output=True)
def check(name,ok,**extra):
    checks.append({'name':name,'passed':bool(ok),**extra})
    print(json.dumps(checks[-1]),flush=True)
    assert ok,name
def health(name=WEB):
    code="import urllib.request,urllib.error,json;\ntry:\n r=urllib.request.urlopen('http://127.0.0.1:8080/ops/health/',timeout=4)\nexcept urllib.error.HTTPError as e:r=e\nprint(json.dumps({'status':r.code,'body':r.read().decode()}))"
    return json.loads(run('docker','exec',name,'python','-c',code).stdout)
def wait_health(status,name=WEB):
    end=time.monotonic()+40
    while time.monotonic()<end:
        try:
            result=health(name)
            if result['status']==status:return result
        except (subprocess.CalledProcessError,ValueError):pass
        time.sleep(1)
    raise RuntimeError('Health deadline: '+name)
def identity(path):
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
        rows=db.execute('SELECT id,original_path,asset_id FROM core_sourceoccurrence ORDER BY id').fetchall()
        quotes=db.execute('SELECT id,version,name FROM quotation_quotedraft ORDER BY id').fetchall()
    return hashlib.sha256(json.dumps([rows,quotes],ensure_ascii=False).encode()).hexdigest()
def main():
    assert DB.resolve().is_relative_to(STAGE.resolve())
    mounts=json.loads(run('docker','inspect','--format','{{json .Mounts}}',WEB).stdout)
    assert next(m for m in mounts if m['Destination']=='/data/database')['Source']==str(DB.parent)
    live=run('docker','inspect','--format','{{.Image}}','rongke-business-web-1').stdout.strip()
    DRILL.mkdir(mode=0o700)
    backup=DRILL/'verified-backup.sqlite3'
    with sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(backup) as dst:
        src.backup(dst)
        check('consistent candidate backup',dst.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not dst.execute('PRAGMA foreign_key_check').fetchall())
    before=identity(backup)
    run('docker','stop',WEB)
    saved=DRILL/'originals-before-fault';saved.mkdir()
    for path in DB.parent.glob('registry.sqlite3*'):
        path.rename(saved/path.name)
    DB.write_bytes(b'ISOLATED PARITY DATABASE FAULT -- NOT A SQLITE DATABASE')
    try:
        run('docker','start',WEB)
        failed=wait_health(503)
        check('real corrupt database fails closed',failed['body']=='{"service": "rongke-workbench", "status": "unavailable"}',status=failed['status'])
    finally:
        run('docker','stop',WEB)
        for path in DB.parent.glob('registry.sqlite3*'):
            path.rename(DRILL/('corrupt-'+path.name))
        shutil.copy2(backup,DB)
        run('docker','start',WEB)
    check('verified backup restores healthy service',wait_health(200)['status']==200)
    check('restored sources and saved quotes preserved',identity(DB)==before)
    run('docker','kill','--signal','KILL',WEB)
    run('docker','start',WEB)
    check('container crash restarts successfully',wait_health(200)['status']==200)
    with sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True) as db:
        check('post-crash SQLite integrity',db.execute('PRAGMA integrity_check').fetchone()[0]=='ok' and not db.execute('PRAGMA foreign_key_check').fetchall())
    check('live container image retained',run('docker','inspect','--format','{{.Image}}','rongke-business-web-1').stdout.strip()==live)
    (STAGE/'evidence/recovery.json').write_text(json.dumps({'isolated_only':True,'checks':checks},indent=2))

if __name__=='__main__':main()

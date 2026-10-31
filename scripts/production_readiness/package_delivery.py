"""Final local snapshots and non-credential report package."""
import sqlite3,json,hashlib,zipfile,shutil,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/production-readiness';PRIVATE=OUT/'private-backups'
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()
assert json.loads((OUT/'database-preservation.json').read_text(encoding='utf8'))['unchanged']
assert json.loads((OUT/'isolated-cleanup.json').read_text(encoding='utf8'))['temporary_credentials_removed']
source=sqlite3.connect('file:'+(ROOT/'runtime/registry/registry.sqlite3').as_posix()+'?mode=ro',uri=True)
target=PRIVATE/'registry-after-readiness.sqlite3'
if target.exists():raise RuntimeError('Refusing to overwrite final snapshot')
db=sqlite3.connect(target);source.backup(db);source.close();assert db.execute('pragma integrity_check').fetchone()[0]=='ok';assert not list(db.execute('pragma foreign_key_check'));db.close()
with zipfile.ZipFile(PRIVATE/'code-after-readiness.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for folder in ['backend','scripts','tests']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and p.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in p.parts:archive.write(p,p.relative_to(ROOT).as_posix())
    archive.write(ROOT/'requirements.txt','requirements.txt');archive.write(ROOT/'requirements-dev.txt','requirements-dev.txt')
shutil.copyfile(ROOT/'requirements.txt',PRIVATE/'requirements-after-readiness.txt')
with zipfile.ZipFile(PRIVATE/'code-before-readiness.zip') as archive:
    old={n:hashlib.sha256(archive.read(n)).hexdigest() for n in archive.namelist()}
with zipfile.ZipFile(PRIVATE/'code-after-readiness.zip') as archive:
    new={n:hashlib.sha256(archive.read(n)).hexdigest() for n in archive.namelist()}
changes={'modified':[n for n in sorted(set(old)&set(new)) if old[n]!=new[n]],'new':sorted(set(new)-set(old)),'removed':sorted(set(old)-set(new)),'baseline':'previous business-phase final code snapshot; original requirements saved separately'}
(OUT/'changed-code.json').write_text(json.dumps(changes,ensure_ascii=False,indent=2),encoding='utf8')
backups={}
for name in ['registry-before-readiness.sqlite3','registry-after-readiness.sqlite3','controlled-attachments.zip','code-before-readiness.zip','code-after-readiness.zip','requirements-before-readiness.txt','requirements-after-readiness.txt']:
    path=PRIVATE/name;backups[name]={'bytes':path.stat().st_size,'sha256':digest(path)}
(OUT/'backup-manifest.json').write_text(json.dumps({'private_backup_folder':'private-backups','files':backups,'restoration':'before DB + all controlled attachments temporary restore verified; after integrity and foreign keys verified','not_offsite':True},ensure_ascii=False,indent=2),encoding='utf8')
with urllib.request.urlopen('http://127.0.0.1:8876/login/',timeout=15) as response:assert response.status==200
members=[]
for p in OUT.rglob('*'):
    relative=p.relative_to(OUT)
    if 'node_modules' in relative.parts or 'private-backups' in relative.parts:continue
    if p.is_file() and p.suffix in ['.md','.json','.jsonl','.png','.xlsx','.log','.txt','.mjs'] and p.name not in ['delivery-manifest.json'] and not p.name.startswith('.'):
        members.append(p)
archive_path=OUT/'production-readiness-delivery.zip'
with zipfile.ZipFile(archive_path,'w',zipfile.ZIP_DEFLATED) as archive:
    for p in sorted(members):archive.write(p,p.relative_to(OUT).as_posix())
with zipfile.ZipFile(archive_path) as archive:assert archive.testzip() is None
manifest={'package':archive_path.name,'bytes':archive_path.stat().st_size,'sha256':digest(archive_path),'file_count':len(members),'private_backups_or_credentials_included':False,'final_conclusion':'满足条件后可以正式使用','business_approval_performed':False,'technical_tests':242}
(OUT/'delivery-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(manifest,ensure_ascii=False))

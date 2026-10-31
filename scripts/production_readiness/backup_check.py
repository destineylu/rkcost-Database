"""Consistent database and controlled attachment backup with isolated restoration."""
import sqlite3,json,hashlib,zipfile,tempfile,shutil,sys
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[2];RUNTIME=ROOT/'runtime/registry';OUT=RUNTIME/'production-readiness';PRIVATE=OUT/'private-backups'
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()
def fingerprint(path):
    db=sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True);result={}
    for (table,) in db.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%' order by name"):
        if table=='django_session':continue
        cols=[r[1] for r in db.execute('pragma table_info("'+table+'")')]
        cols=[c for c in cols if not(table=='auth_user' and c=='last_login')]
        select=','.join('"'+c+'"' for c in cols)
        lines=sorted(json.dumps(r,ensure_ascii=False,default=str) for r in db.execute('select '+select+' from "'+table+'"'))
        result[table]={'rows':len(lines),'columns':cols,'sha256':hashlib.sha256('\n'.join(lines).encode()).hexdigest()}
    db.close();return result
if '--verify' in sys.argv:
    before=json.loads((OUT/'database-before-fingerprint.json').read_text(encoding='utf8'));after=fingerprint(RUNTIME/'registry.sqlite3')
    changes=[k for k in sorted(set(before)|set(after)) if before.get(k)!=after.get(k)]
    report={'unchanged':not changes,'tables':len(after),'changes':changes,'excluded':'django_session and auth_user.last_login only'}
    (OUT/'database-preservation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');assert not changes,changes;print(json.dumps(report));raise SystemExit
PRIVATE.mkdir(parents=True,exist_ok=True);backup=PRIVATE/'registry-before-readiness.sqlite3'
if backup.exists():raise SystemExit('Refusing to overwrite initial backup')
source=sqlite3.connect('file:'+(RUNTIME/'registry.sqlite3').as_posix()+'?mode=ro',uri=True);dest=sqlite3.connect(backup);source.backup(dest);source.close();dest.close()
before=fingerprint(backup);(OUT/'database-before-fingerprint.json').write_text(json.dumps(before,ensure_ascii=False,indent=2),encoding='utf8')
files=[]
for folder in ['evidence','native-uploads','quote-uploads','formal-work-uploads']:
    for p in (RUNTIME/folder).rglob('*'):
        if p.is_file():
            if p.is_symlink() or not p.resolve().is_relative_to((RUNTIME/folder).resolve()):raise RuntimeError('Linked attachment')
            files.append(p)
for name in ['web-session.key','rk-access-lifecycle.json']:
    if (RUNTIME/name).is_file():files.append(RUNTIME/name)
entries=[{'relative_path':p.relative_to(RUNTIME).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in files]
with zipfile.ZipFile(PRIVATE/'controlled-attachments.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for p,e in zip(files,entries):
        archive.write(p,e['relative_path'])
        if digest(p)!=e['sha256']:raise RuntimeError('Attachment changed during backup; retry under write pause')
with tempfile.TemporaryDirectory(prefix='rongke-restore-') as temp:
    temp=Path(temp);restored=sqlite3.connect(temp/'registry.sqlite3');original=sqlite3.connect(backup);original.backup(restored);original.close()
    integrity=restored.execute('pragma integrity_check').fetchone()[0];foreign=list(restored.execute('pragma foreign_key_check'));restored.close()
    assert integrity=='ok' and not foreign
    with zipfile.ZipFile(PRIVATE/'controlled-attachments.zip') as archive:
        for e in entries:
            p=temp/e['relative_path'];p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(archive.read(e['relative_path']));assert digest(p)==e['sha256']
    assert fingerprint(temp/'registry.sqlite3')==before
with zipfile.ZipFile(PRIVATE/'code-before-readiness.zip','w',zipfile.ZIP_DEFLATED) as archive:
    for folder in ['backend','scripts','tests']:
        for p in (ROOT/folder).rglob('*'):
            if p.is_file() and p.suffix in ['.py','.html','.css','.js','.ps1'] and '__pycache__' not in p.parts:archive.write(p,p.relative_to(ROOT).as_posix())
report={'timestamp_utc':datetime.now(timezone.utc).isoformat(),'database_bytes':backup.stat().st_size,'database_sha256':digest(backup),'restore_integrity':integrity,'foreign_key_violations':len(foreign),'tables_compared':len(before),'attachment_count':len(entries),'attachment_bytes':sum(e['bytes'] for e in entries),'all_attachment_hashes_verified_after_restore':True,'attachments':entries,'original_roots_backed_up_in_full':False,'scope_note':'备份数据库和受控证据/上传附件及会话密钥；原始融科两目录须单独保留并纳入企业异盘备份。本次无全量原始文件异盘副本。','private_backup_acl_required':True}
(OUT/'backup-restore.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='attachments'},ensure_ascii=False))

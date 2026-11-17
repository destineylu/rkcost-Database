"""Run on NAS host after extraction, before initializing the isolated registry."""
import hashlib
import json
import secrets
import sqlite3
from pathlib import Path

root = Path('/volume1/docker/rongke-workbench')
report = json.loads((root/'config/migration-report.json').read_text())
issues = []
for i,item in enumerate(report['files']):
    p = root/item['path']
    if not p.is_file() or p.stat().st_size != item['size']:
        issues.append({'path':item['path'],'error':'missing or size mismatch'})
        continue
    with p.open('rb') as f:
        sha = hashlib.file_digest(f,'sha256').hexdigest()
    if sha != item['sha256']:
        issues.append({'path':item['path'],'error':'SHA256 mismatch'})
    if i%500==0:
        print('Verified',i,flush=True)
db = root/'data/database/registry.sqlite3'
with db.open('rb') as f:
    assert hashlib.file_digest(f,'sha256').hexdigest()==report['snapshot_sha256']
with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as c:
    integrity = c.execute('PRAGMA integrity_check').fetchall()
    foreign = c.execute('PRAGMA foreign_key_check').fetchall()
    differences = {t:{'expected':n,'actual':c.execute('SELECT count(*) FROM "'+t+'"').fetchone()[0]}
                   for t,n in report['table_counts'].items() if c.execute('SELECT count(*) FROM "'+t+'"').fetchone()[0]!=n}
result = {'verified_files':len(report['files']), 'verified_bytes':sum(x['size'] for x in report['files']),
          'issues':issues,'integrity':integrity,'foreign_keys':foreign,'table_count_differences':differences,
          'all_passed':not issues and integrity==[('ok',)] and not foreign and not differences}
(root/'reports/transfer-verification.json').write_text(json.dumps(result,indent=2))
assert result['all_passed'], result
for name in ['session.key','embedding.key']:
    path = root/'config'/name
    with path.open('x') as f:
        f.write(secrets.token_urlsafe(48)+'\n')
    path.chmod(0o600)
print(json.dumps(result),flush=True)

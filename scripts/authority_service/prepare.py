"""Back up real registry; permission-only migration, no role assignments."""
import hashlib,json,os,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(Path(__file__).parent))
sys.stdout.reconfigure(encoding='utf8')
from state import capture,legacy_unchanged,connect
OUT=ROOT/'docs/authority-service';OUT.mkdir(exist_ok=True)
baseline_path=OUT/'baseline.json';now={m:capture(m) for m in ['registry','demo']}
if not baseline_path.exists():baseline_path.write_text(json.dumps(now,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
baseline=json.loads(baseline_path.read_text(encoding='utf8'))
assert legacy_unchanged(baseline['registry'],now['registry'])
assert all(baseline['registry'][k]==now['registry'][k] for k in ['profiles','permissions','groups'])
backup=ROOT/'runtime/registry/backups/registry-before-t10b32.sqlite3';backup.parent.mkdir(exist_ok=True)
if not backup.exists():
    with connect(ROOT/'runtime/registry/registry.sqlite3') as source,sqlite3.connect(backup) as target:source.backup(target)
with connect(backup) as db:assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.core.management import call_command
call_command('migrate','core','0006_contract_authority_permissions',verbosity=0)
after=capture('registry');assert after==now['registry']
report={'task':'T10-B3.2','new_models':0,'new_fields':0,'permission_definitions_added':2,
    'real_role_assignments_added':0,'real_domain_and_scope_unchanged':True,
    'backup_file':backup.relative_to(ROOT).as_posix(),'backup_sha256':hashlib.sha256(backup.read_bytes()).hexdigest(),
    'backup_integrity':'ok','PostgreSQL_executed':False,'business_approval':False}
(OUT/'migration-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps(report))

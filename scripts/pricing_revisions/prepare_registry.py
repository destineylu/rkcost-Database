"""Back up local registry, add one empty draft table, preserve real facts/grants."""
import hashlib,json,os,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts/workbench'));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.serializers.json import DjangoJSONEncoder
from backend.core.models import SourceGrant,AuditEvent,PriceDraftRevision
from fingerprints import domain_fingerprints,original_fingerprints
OUT=ROOT/'docs/pricing-revisions';OUT.mkdir(parents=True,exist_ok=True)
def scope():
    data={'grants':list(SourceGrant.objects.order_by('id').values()),'audit':list(AuditEvent.objects.order_by('id').values()),
        'actors':[{'id':u.pk,'name':u.username,'active':u.is_active,'super':u.is_superuser,'staff':u.is_staff,
            'groups':list(u.groups.order_by('pk').values_list('pk',flat=True)),'permissions':list(u.user_permissions.order_by('pk').values_list('pk',flat=True))} for u in User.objects.order_by('pk')]}
    return hashlib.sha256(json.dumps(data,cls=DjangoJSONEncoder,sort_keys=True,separators=(',',':')).encode()).hexdigest()
old=json.loads((ROOT/'docs/pricing/real-baseline.json').read_text(encoding='utf8'))
baseline={'domain':domain_fingerprints(),'originals':original_fingerprints(ROOT),'grants_audit_roles_sha256':scope()}
assert baseline['domain']==old['domain'] and baseline['originals']==old['originals']
f=OUT/'real-baseline.json'
if f.exists():assert json.loads(f.read_text(encoding='utf8'))==baseline
else:f.write_text(json.dumps(baseline,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
backup=settings.WORKBENCH_ROOT/'backups/registry-before-t10b2.sqlite3';backup.parent.mkdir(exist_ok=True)
if not backup.exists():
    with sqlite3.connect(settings.DATABASES['default']['NAME']) as source,sqlite3.connect(backup) as target:source.backup(target)
with sqlite3.connect('file:'+backup.as_posix()+'?mode=ro',uri=True) as check:assert check.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
call_command('migrate','core','0005_price_draft_revision',verbosity=0)
assert not PriceDraftRevision.objects.exists()
assert baseline=={'domain':domain_fingerprints(),'originals':original_fingerprints(ROOT),'grants_audit_roles_sha256':scope()}
report={'task':'T10-B2','new_models':1,'real_draft_revisions':0,'real_grants_and_business_unchanged':True,
    'backup_file':'runtime/registry/backups/registry-before-t10b2.sqlite3','backup_sha256':hashlib.sha256(backup.read_bytes()).hexdigest(),
    'backup_integrity':'ok','PostgreSQL_executed':False,'business_approval':False}
(OUT/'migration-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps(report))

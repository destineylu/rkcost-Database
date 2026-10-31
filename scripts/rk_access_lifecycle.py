"""RK local development admin access; explicit production role downshift.

Current local loopback Registry only. Never modifies original PDF, OCR fields,
contract authority, review signatures, or PricePublication. No pretend approval.

Usage:
  python scripts/rk_access_lifecycle.py --enable-development --yes
  python scripts/rk_access_lifecycle.py --status
  # At formal launch, AFTER creating another independently authenticated admin:
  python scripts/rk_access_lifecycle.py --go-live --role first --yes
  python scripts/rk_access_lifecycle.py --go-live --role second --yes

Production transition requires the REAL RK password plus an independent actual
administrator. When production, RK has exactly one review stage, no superuser.
"""
from pathlib import Path
import sys,os,json,hashlib,sqlite3,uuid,argparse,getpass
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from django.db import transaction
from django.contrib.auth import get_user_model,authenticate
from django.contrib.auth.models import Permission
from django.utils import timezone as django_timezone
from backend.core.models import SourceOccurrence,SourceGrant,AuditEvent,PricePublication,ContractVersion,MachinePriceIntake
from backend.workbench.v9_queue_store import permitted_sources
from backend.core.validation import canonical_digest

FOLDER=ROOT/'runtime/registry'
STATE=FOLDER/'rk-access-lifecycle.json'
DB=FOLDER/'registry.sqlite3'
PROD_ROLES={'first':'review_v9_stage','second':'add_reviewdecision'}

def assert_local():
 if settings.WORKBENCH_MODE!='registry' or '127.0.0.1' not in settings.ALLOWED_HOSTS:
  raise RuntimeError('Dev privilege bootstrap is allowed only in the loopback Registry')
 if str(settings.DATABASES['default']['NAME'])!=str(DB):
  raise RuntimeError('Refusing access change against unexpected Registry database')

def now():return datetime.now(timezone.utc).isoformat()
def get_user():
 u=get_user_model().objects.filter(username='RK',is_active=True).first()
 if not u or not u.has_usable_password():raise RuntimeError('Active RK account with usable credentials required')
 return u
def load():
 return json.loads(STATE.read_text(encoding='utf8')) if STATE.exists() else None
def save(data):
 tmp=STATE.with_suffix('.tmp')
 tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
 os.replace(tmp,STATE)
def backup():
 parent=FOLDER/'backups';parent.mkdir(parents=True,exist_ok=True)
 target=parent/('registry-before-rk-dev-access-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.sqlite3')
 if target.exists():raise RuntimeError('Backup path collision')
 inp=sqlite3.connect(DB);out=sqlite3.connect(target)
 try:inp.backup(out)
 finally:out.close();inp.close()
 if target.stat().st_size<=1e6:raise RuntimeError('Registry backup unexpectedly small')
 return target
def audit(actor,operation,details):
 key=uuid.uuid5(uuid.NAMESPACE_URL,'rk-role-bootstrap:'+operation+':'+canonical_digest(details))
 if not AuditEvent.objects.filter(idempotency_key=key).exists():
  AuditEvent.objects.create(actor=actor,operation=operation,entity_type='User',entity_id=uuid.uuid5(uuid.NAMESPACE_URL,'registry-user:RK'),
                            idempotency_key=key,payload=details)
def snapshot():
 u=get_user()
 sources=list(SourceGrant.objects.filter(user=u).values('occurrence_id','can_review','revoked_at'))
 return {'is_staff':u.is_staff,'is_superuser':u.is_superuser,
   'permissions':sorted(str(p) for p in u.user_permissions.values_list('id',flat=True)),
   'groups':sorted(str(x) for x in u.groups.values_list('id',flat=True)),
   'source_grants':{str(x['occurrence_id']):{'can_review':x['can_review'],
                      'revoked_at':x['revoked_at'].isoformat() if x['revoked_at'] else None} for x in sources}}
def enable():
 current=load();u=get_user()
 if current:
  if current.get('phase')!='development':raise RuntimeError('Production state must not be silently elevated to development')
  assert u.is_staff and u.is_superuser
  print(json.dumps({'state':'DEVELOPMENT_ALREADY_ENABLED','rk_superuser':True,'controlled_source_grants':SourceGrant.objects.filter(user=u,can_review=True,revoked_at__isnull=True).count(),
    'approved_history_prices':PricePublication.objects.count()},ensure_ascii=False,indent=2));return
 if u.is_staff or u.is_superuser:raise RuntimeError('RK has existing elevated rights; refuse to overwrite role baseline')
 original=snapshot()
 if len(original['source_grants'])!=27:raise RuntimeError('Baseline source grant count is not expected: review before enabling')
 sources=list(SourceOccurrence.objects.all())
 if len(sources)!=531:raise RuntimeError('Controlled source inventory changed; review bootstrap scope before enabling')
 backup_path=backup()
 with transaction.atomic():
  rk=get_user_model().objects.select_for_update().get(pk=u.pk)
  rk.is_staff=True;rk.is_superuser=True
  rk.save(update_fields=['is_staff','is_superuser'])
  existing={str(s) for s in SourceGrant.objects.filter(user=rk).values_list('occurrence_id',flat=True)}
  new=[SourceGrant(occurrence_id=s.id,user=rk,can_review=True) for s in sources if str(s.id) not in existing]
  if new:SourceGrant.objects.bulk_create(new,batch_size=100)
  # Development only: all 531 existing local source grants can be inspected.
  SourceGrant.objects.filter(user=rk,occurrence_id__in=[s.id for s in sources]).update(can_review=True,revoked_at=None)
  audit(rk,'dev_access.enable',{'scope':'local-only','user':'RK','development_superuser':True,
      'sources_count':len(sources),'legacy_grants_preserved_in_baseline':len(existing),
      'formal_contracts_approved':0,'formal_prices_approved':0})
 state={'schema':'rk-development-authorization-v1','phase':'development','enabled_utc':now(),
        'account':'RK','baseline':original,'original_scope_count':len(sources),
        'backup':str(backup_path),
        'go_live_requires':'explicit real RK password and a second active superuser; choose FIRST or SECOND'}
 save(state)
 u=get_user()
 assert u.is_staff and u.is_superuser
 assert SourceGrant.objects.filter(user=u,can_review=True,revoked_at__isnull=True).count()==531
 print(json.dumps({'state':'DEVELOPMENT_ACCESS_ENABLED','RK_admin':u.is_superuser,'RK_staff':u.is_staff,
   'RK_source_grants':531,'backup':str(backup_path),
   'role_switch':'python scripts/rk_access_lifecycle.py --go-live --role first|second --yes',
   'formal_prices_approved':PricePublication.objects.count(),
   'formal_contracts_confirmed':ContractVersion.objects.filter(authority_state='confirmed',applicability_confirmed=True).count()},ensure_ascii=False,indent=2))

def go_live(role):
 state=load()
 if not state or state.get('phase')!='development':raise RuntimeError('No active development privilege lease')
 rk=get_user()
 others=get_user_model().objects.filter(is_active=True,is_superuser=True).exclude(pk=rk.pk).exclude(username__startswith='system-')
 if not others.exists():
  raise RuntimeError('Create a SEPARATE authenticated administrator before RK becomes first/second reviewer')
 pw=getpass.getpass('RK account password (local only; never logged): ')
 authenticated=authenticate(username='RK',password=pw)
 del pw
 if authenticated is None or authenticated.pk!=rk.pk:raise RuntimeError('RK password authentication failed')
 old=state['baseline'];scope=set(permitted_sources(rk.pk))
 if not scope:raise RuntimeError('No original RK 94-source V9 scope was found')
 doc={s.asset.sha256:s.id for s in SourceOccurrence.objects.filter(registry_namespace='pdf-price-corpus-source-v1').select_related('asset')}
 allowed={doc[s] for s in scope if s in doc}
 if len(allowed)!=len(scope):raise RuntimeError('Cannot locate exact original RK source scope')
 role_permission=Permission.objects.get(content_type__app_label='core',codename=PROD_ROLES[role])
 backup_path=backup()
 with transaction.atomic():
  rk=get_user_model().objects.select_for_update().get(pk=rk.pk)
  # Development-made blanket sources must not survive go-live.
  for x in SourceGrant.objects.filter(user=rk):
   prior=old['source_grants'].get(str(x.occurrence_id))
   if x.occurrence_id in allowed:
    x.can_review=True;x.revoked_at=None
   elif prior:
    x.can_review=prior['can_review']
    from django.utils.dateparse import parse_datetime
    x.revoked_at=parse_datetime(prior['revoked_at']) if prior['revoked_at'] else None
   else:
    x.can_review=False;x.revoked_at=django_timezone.now()
   x.save(update_fields=['can_review','revoked_at'])
  rk.is_staff=False;rk.is_superuser=False
  rk.save(update_fields=['is_staff','is_superuser'])
  rk.user_permissions.set([role_permission])
  rk.groups.clear()
  audit(rk,'dev_access.go_live_role',{'user':'RK','role':role,
    'permissions':[PROD_ROLES[role]],'authorized_PDF_sources':len(allowed),
    'all_dev_superuser_rights_revoked':True,'separate_admin_exists':True,
    'no_price_signatures_fabricated':True})
 state['phase']='production';state['production_utc']=now()
 state['production_RK_role']=role;state['production_source_scope_count']=len(allowed)
 state['production_backup']=str(backup_path)
 save(state)
 rk=get_user()
 assert not rk.is_staff and not rk.is_superuser
 assert rk.has_perm('core.'+PROD_ROLES[role])
 assert not rk.has_perm('core.publish_price')
 assert rk.has_perm('core.review_v9_stage')!=rk.has_perm('core.add_reviewdecision')
 print(json.dumps({'state':'PRODUCTION_ROLE_APPLIED','RK_role':role,
    'RK_is_staff':False,'RK_is_superuser':False,'PDF_grants':len(allowed),
    'separate_administrator_preserved':True},ensure_ascii=False,indent=2))

def status():
 state=load();rk=get_user()
 print(json.dumps({'phase':state.get('phase') if state else 'unconfigured',
    'RK_is_staff':rk.is_staff,'RK_is_superuser':rk.is_superuser,
    'RK_review_first_permission':rk.has_perm('core.review_v9_stage'),
    'RK_review_second_permission':rk.has_perm('core.add_reviewdecision'),
    'RK_price_publish_permission':rk.has_perm('core.publish_price'),
    'RK_active_source_grants':SourceGrant.objects.filter(user=rk,can_review=True,revoked_at__isnull=True).count(),
    'formal_prices_published':PricePublication.objects.count(),
    'machine_price_rows':MachinePriceIntake.objects.count()},ensure_ascii=False,indent=2))

if __name__=='__main__':
 p=argparse.ArgumentParser()
 group=p.add_mutually_exclusive_group(required=True)
 group.add_argument('--enable-development',action='store_true')
 group.add_argument('--go-live',action='store_true')
 group.add_argument('--status',action='store_true')
 p.add_argument('--role',choices=['first','second'])
 p.add_argument('--yes',action='store_true')
 args=p.parse_args()
 assert_local()
 if args.status:status()
 elif args.enable_development:
  if not args.yes:raise SystemExit('Require --yes to grant local development administrator privileges')
  enable()
 else:
  if not args.yes or not args.role:raise SystemExit('Requires --role first|second --yes')
  go_live(args.role)

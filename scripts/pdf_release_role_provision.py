"""Explicit, authenticated role and source-grant setup for real PDF price approvers.

Default mode is a read-only plan. --apply --yes requires an ACTIVE operator with
valid password and superuser or auth.change_user+core.add_sourcegrant rights.
Cannot bootstrap human identities, cannot approve prices or contracts.
"""
import os,sys,argparse,getpass,json,uuid,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model,authenticate
from django.contrib.auth.models import Permission
from django.db import transaction
from backend.core.models import SourceGrant,SourceOccurrence,AuditEvent
from backend.workbench.v9_queue_store import permitted_sources

ROLES={
 'first':['review_v9_stage'],
 'second':['add_reviewdecision'],
 'publisher':['publish_price'],
 'authority':['propose_contract_authority','confirm_contract_authority','add_catalogchange','confirm_catalog_link'],
}
def main():
 p=argparse.ArgumentParser()
 p.add_argument('--first',default='RK')
 p.add_argument('--second',default='')
 p.add_argument('--publisher',default='')
 p.add_argument('--authority',default='')
 p.add_argument('--apply',action='store_true')
 p.add_argument('--yes',action='store_true')
 p.add_argument('--operator',default='')
 a=p.parse_args()
 if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Registry mode required')
 assignments={'first':a.first,'second':a.second,'publisher':a.publisher,'authority':a.authority}
 usernames=list(assignments.values())
 user_model=get_user_model()
 users={u.username:u for u in user_model.objects.filter(username__in=[x for x in usernames if x])}
 sources=permitted_sources(users['RK'].pk) if 'RK' in users else set()
 controlled=list(SourceOccurrence.objects.filter(registry_namespace='pdf-price-corpus-source-v1',
                      asset__sha256__in=sources).select_related('asset'))
 scope={occ.asset.sha256 for occ in controlled}
 if len(scope)!=len(controlled):raise RuntimeError('Ambiguous controlled source records')
 summary={'current_usernames':assignments,'existing_real_users':{role:bool(name in users and users[name].is_active and not name.startswith('system-')) for role,name in assignments.items()},
          'source_scope':'Only pre-existing RK V9 source grants, no expansion',
          'RK_existing_source_pdfs':len(sources),
          'already_controlled_RK_source_pdfs':len(scope),
          'V9_sources_not_in_machine_price_catalog':len(sources-scope),
          'missing_existing_user_accounts':[name for name in usernames if name and name not in users],
          'pending_roles':ROLES,
          'operator_permission_required':'active authenticated admin or auth.change_user + core.add_sourcegrant',
          'formal_business_approvals':0}
 if not a.apply:
  print(json.dumps({'mode':'PLAN_ONLY_NO_PRIVILEGE_CHANGES',**summary},ensure_ascii=False,indent=2))
  return
 if not a.yes or not a.operator:raise RuntimeError('Require --apply --yes and explicit --operator')
 if not all(summary['existing_real_users'].values()):raise RuntimeError('All reviewer identities must be existing active non-system human accounts')
 if len({a.first,a.second,a.publisher})!=3:raise RuntimeError('First reviewer, second reviewer, publisher MUST differ')
 auth_password=getpass.getpass('Authorized operator account password (never printed): ')
 operator=authenticate(username=a.operator,password=auth_password)
 del auth_password
 if not operator or not operator.is_active or not (operator.is_superuser or operator.has_perms(['auth.change_user','core.add_sourcegrant'])):
  raise RuntimeError('No verified operator with permission to manage roles and source grants')
 permissions={key:Permission.objects.get(content_type__app_label='core',codename=key)
      for names in ROLES.values() for key in names}
 with transaction.atomic():
  for role,name in assignments.items():
   user=users[name]
   user.user_permissions.add(*[permissions[perm] for perm in ROLES[role]])
   for occ in controlled:
    grant,created=SourceGrant.objects.get_or_create(occurrence=occ,user=user,
                      defaults={'can_review':True})
    if not created and (not grant.can_review or grant.revoked_at is not None):
     raise RuntimeError('Revoked/restricted source grant requires separate explicit reauthorization')
   receipt_payload={'role':role,'username':name,'permissions':ROLES[role],
                   'source_scope_SHA256':hashlib.sha256(','.join(sorted(scope)).encode()).hexdigest(),
                   'granted_source_count':len(controlled),'contract_authority_confirmed':False,
                   'formal_prices_published':0}
   uid=uuid.uuid5(uuid.NAMESPACE_URL,'pdf-human-roles:'+role+':'+name+':'+receipt_payload['source_scope_SHA256'])
   if not AuditEvent.objects.filter(idempotency_key=uid).exists():
    AuditEvent.objects.create(actor=operator,operation='pdf_release.roles.provision',entity_type='User',
       entity_id=uuid.uuid5(uuid.NAMESPACE_URL,'registry-user:'+name),
       idempotency_key=uid,payload=receipt_payload)
 print(json.dumps({'mode':'HUMAN_OPERATOR_PROVISIONED','source_grant_assignments':len(controlled)*4,
                   'permissions_assigned':assignments,'formal_prices_published':0},ensure_ascii=False,indent=2))
if __name__=='__main__':main()

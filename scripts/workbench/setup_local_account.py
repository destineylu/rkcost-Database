"""Configure the user's requested RK identity with read-only source grants."""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
parser=argparse.ArgumentParser();parser.add_argument('--username',required=True);args=parser.parse_args()
if args.username!='RK':raise SystemExit('This authorized setup is restricted to the requested RK account')
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import transaction
from backend.core.models import SourceOccurrence,SourceGrant
from fingerprints import domain_fingerprints,original_fingerprints
OUT=ROOT/'docs/workbench';OUT.mkdir(parents=True,exist_ok=True)
before={'domain':domain_fingerprints(),'originals':original_fingerprints(ROOT)}
path=OUT/'real-baseline.json'
if path.exists():assert json.loads(path.read_text(encoding='utf8'))==before,'Business facts changed: create a new verification baseline'
else:path.write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
call_command('migrate',verbosity=0)
access_path=settings.WORKBENCH_ROOT/'login-RK.json'
if access_path.exists():
    access=json.loads(access_path.read_text(encoding='utf8'))
    user=User.objects.get(username='RK',pk=access['user_id'])
    assert user.check_password(access['password']) and not user.is_staff and not user.is_superuser
    assert user.user_permissions.count()==0 and user.groups.count()==0
else:
    if User.objects.filter(username='RK').exists():raise RuntimeError('Existing RK account is not managed by this authorized setup')
    password=secrets.token_urlsafe(18)
    with transaction.atomic():
        user=User.objects.create_user(username='RK',first_name='RK',password=password)
        sources=list(SourceOccurrence.objects.filter(registry_namespace='inventory-v1'))
        assert len(sources)==27
        for source in sources:SourceGrant.objects.create(user=user,occurrence=source,can_review=False)
    access={'username':'RK','password':password,'user_id':user.id,'url':'http://127.0.0.1:8765/',
        'scope':'User requested RK account; read only for 27 selected original sources; no business confirmation/publication'}
    with access_path.open('x',encoding='utf8') as stream:json.dump(access,stream,ensure_ascii=False,indent=2)
assert before=={'domain':domain_fingerprints(),'originals':original_fingerprints(ROOT)}
grants=SourceGrant.objects.filter(user=user,revoked_at__isnull=True)
assert grants.count()==27 and not grants.filter(can_review=True).exists()
report={'task':'T10-A','requested_account':'RK','active_read_grants':27,'review_grants':0,'staff':False,'superuser':False,
    'account_authorization':'direct user reply RK','business_rows_unchanged':True,'originals_unchanged':True,
    'price_publications':0,'credentials_file':'runtime/registry/login-RK.json'}
(OUT/'account-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(report,ensure_ascii=False))


"""Add two synthetic originals and two narrowly granted demo accounts. No real writes."""
import json,os,secrets,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='demo';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.contrib.auth.models import User
from scripts.price_workflow.fixtures import make,grant_permissions
from scripts.authority_service.state import capture,legacy_unchanged

assert settings.WORKBENCH_ROOT.resolve()==(ROOT/'runtime/workbench-demo').resolve()
baseline=json.loads((ROOT/'docs/price-workflow/baseline.json').read_text(encoding='utf8'))
assert capture('registry')==baseline['registry']
access_path=settings.WORKBENCH_ROOT/'access.json'
access=json.loads(access_path.read_text(encoding='utf8'))
people={}
for name,codes in [('demo-second-reviewer',['add_reviewdecision']),('demo-price-approver',['add_reviewdecision','publish_price'])]:
    user,created=User.objects.get_or_create(username=name)
    if created:
        password=secrets.token_urlsafe(24);user.set_password(password);user.save()
        access['accounts'][name]={'username':name,'password':password}
    people[name]=grant_permissions(user,codes)
access_path.write_text(json.dumps(access,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
report=make(settings.WORKBENCH_ROOT,loader=User.objects.get(username='demo-private-loader'),
    first=User.objects.get(username='demo-reviewer'),second=people['demo-second-reviewer'],
    approver=people['demo-price-approver'],reader=User.objects.get(username='demo-reader'))
assert capture('registry')==baseline['registry']
assert legacy_unchanged(baseline['demo'],capture('demo'))
(ROOT/'docs/price-workflow/demo-fixture.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='fields'},ensure_ascii=False))

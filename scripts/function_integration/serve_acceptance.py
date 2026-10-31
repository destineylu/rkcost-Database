"""Actual-browser acceptance against a disposable copy; never imports fixtures into Registry."""
import os, sys, json, secrets, sqlite3
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
OUT=ROOT/'runtime/registry/function-integration';TEST=ROOT/'tmp/function-integration-acceptance'
TEST.mkdir(exist_ok=True);db=TEST/'registry-test.sqlite3'
first=not db.exists()
if first:
    source=sqlite3.connect(OUT/'registry-before-function-integration.sqlite3');dest=sqlite3.connect(db)
    source.backup(dest);source.close();dest.close()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
from django.conf import settings
settings.DATABASES['default']['NAME']=db;settings.WORKBENCH_MODE='registry';settings.WORKBENCH_ROOT=TEST
import django;django.setup()
from django.core.management import call_command,execute_from_command_line
call_command('migrate',verbosity=0)
if first:
    from django.contrib.auth import get_user_model
    password=secrets.token_urlsafe(24)
    actor=get_user_model().objects.create_superuser('function-integration-fixture',password=password)
    (OUT/'.browser-credentials.json').write_text(json.dumps({'username':actor.username,'password':password}),encoding='utf8')
execute_from_command_line(['manage.py','runserver','127.0.0.1:8878','--noreload'])

"""Real-file quote technical acceptance on a disposable database, no approvals."""
import os,sys,sqlite3,secrets,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/production-readiness';TMP=ROOT/'tmp/production-readiness';TMP.mkdir(exist_ok=True,parents=True)
db=TMP/'quote-acceptance.sqlite3';first=not db.exists()
if first:
    source=sqlite3.connect(OUT/'private-backups/registry-before-readiness.sqlite3');target=sqlite3.connect(db);source.backup(target);target.close();source.close()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
from django.conf import settings
settings.DATABASES['default']['NAME']=db;settings.WORKBENCH_MODE='registry';settings.WORKBENCH_ROOT=TMP;settings.BUSINESS_SIMULATION_ONLY=True
import django;django.setup()
if first:
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from backend.workbench.business_roles import READ
    password=secrets.token_urlsafe(24);user=get_user_model().objects.create_user('readiness-fixture-quoter',password=password)
    for code in READ:
        app,codename=code.split('.');user.user_permissions.add(Permission.objects.get(content_type__app_label=app,codename=codename))
    assert not user.has_perm('core.add_reviewdecision') and not user.has_perm('core.publish_price')
    packets=json.loads((OUT/'首批合同审核材料.json').read_text(encoding='utf8'))['selected'];selected=next(r for r in packets if 'RK-F-GC-2025-018' in r['codes'])
    source=selected['native_sources'][0];checks=selected['price_cell_checks']
    (OUT/'private-backups/.quote-credentials.json').write_text(json.dumps({'username':user.username,'password':password,'source_file':source['path'],'source_sha256':source['sha256'],'checks':checks},ensure_ascii=False),encoding='utf8')
from django.core.management import execute_from_command_line
execute_from_command_line(['manage.py','runserver','127.0.0.1:8878','--noreload'])

"""One-time STEP 4 table creation, with a consistent SQLite backup."""
import os,sys,json,sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.core.management import call_command
from scripts.authority_service.state import capture
OUT=ROOT/'docs/quotation-mvp';OUT.mkdir(parents=True,exist_ok=True)
before=capture('registry')
backup=ROOT/'runtime/registry/backups'/('before-step4-quotation-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'.sqlite3')
backup.parent.mkdir(parents=True,exist_ok=True)
with closing(sqlite3.connect(settings.DATABASES['default']['NAME'])) as source,closing(sqlite3.connect(backup)) as target:source.backup(target)
call_command('migrate','quotation',verbosity=1)
assert capture('registry')==before,'Historical business data or existing user access changed'
(OUT/'migration.json').write_text(json.dumps({'backup':str(backup),'historical_rows_and_user_access_unchanged':True},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
(OUT/'historical-baseline.json').write_text(json.dumps(before,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print('Only quotation tables added. Historical data unchanged.')

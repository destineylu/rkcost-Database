"""HTTP + authority binding tests and all T06–T09 regressions, isolated DB."""
import ast
import hashlib
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
import django
django.setup()
from django.test.runner import DiscoverRunner
class Recorder(DiscoverRunner):
    def run_suite(self,suite,**kwargs):self.result=super().run_suite(suite,**kwargs);return self.result
runner=Recorder(verbosity=1)
assert runner.run_tests(['tests.workbench','tests.catalog','tests.ocr','tests.parsers','tests.ingestion'])==0 and not runner.result.skipped
files=sorted((ROOT/'backend/workbench').glob('*.py'))+sorted((ROOT/'scripts/workbench').glob('*.py'))+sorted((ROOT/'tests/workbench').glob('*.py'))+[
    ROOT/'backend/core/models.py',ROOT/'backend/settings_web_common.py',ROOT/'backend/settings_workbench.py',ROOT/'backend/settings_web_test.py',ROOT/'backend/urls_web.py']
for p in files:ast.parse(p.read_text(encoding='utf8'))
result={'task':'T10-A','tests_run':runner.result.testsRun,'failures':0,'errors':0,'skipped':0,
    'HTTP_verified':True,'PostgreSQL_executed':False,'business_approval':False,
    'scope':'synthetic HTTP/CSRF/grants/association/authority tests + T06–T09; memory DB only',
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/workbench/test-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='artifact_sha256'}))

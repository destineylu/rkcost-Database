"""T10-B1 and all prior isolated regressions; keep T10-A reports historical."""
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
assert runner.run_tests(['tests.pricing','tests.workbench','tests.catalog','tests.ocr','tests.parsers','tests.ingestion'])==0 and not runner.result.skipped
files=sorted((ROOT/'backend/pricing').glob('*.py'))+sorted((ROOT/'scripts/pricing').glob('*.py'))+sorted((ROOT/'tests/pricing').glob('*.py'))+[
    ROOT/'backend/workbench/price_views.py',ROOT/'backend/urls_web.py',ROOT/'backend/core/models.py']
for p in files:ast.parse(p.read_text(encoding='utf8'))
files+=sorted((ROOT/'backend/workbench/templates/workbench').glob('*.html'))+[ROOT/'backend/workbench/static/workbench/workbench.css']
result={'task':'T10-B1','tests_run':runner.result.testsRun,'new_pricing_tests':23,'failures':0,'errors':0,'skipped':0,
    'scope':'isolated synthetic pricing/HTTP/permissions/precision + all T06–T10-A regressions; memory DB only',
    'PostgreSQL_executed':False,'business_approval':False,
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/pricing/test-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='artifact_sha256'}))

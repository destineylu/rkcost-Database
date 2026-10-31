"""Isolated OCR failure/access tests plus native parser and registry regressions."""
import ast
import hashlib
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_test'
import django
django.setup()
from django.test.runner import DiscoverRunner
class Recorder(DiscoverRunner):
    def run_suite(self,suite,**kwargs):self.result=super().run_suite(suite,**kwargs);return self.result
runner=Recorder(verbosity=1)
assert runner.run_tests(['tests.ocr','tests.parsers','tests.ingestion'])==0 and not runner.result.skipped
files=[ROOT/'backend/ingestion/ocr_adapter.py',ROOT/'backend/ingestion/ocr_windows.ps1']+sorted((ROOT/'scripts/ocr').glob('*.py'))+[ROOT/'tests/ocr/test_ocr.py',ROOT/'requirements.txt']
for p in files:
    if p.suffix=='.py':ast.parse(p.read_text(encoding='utf8'))
result={'task':'T08','tests_run':runner.result.testsRun,'failures':0,'errors':0,'skipped':0,
    'scope':'OCR unit/failure/permission tests and T06/T07 regressions; identities/decisions memory-only',
    'HTTP_verified':False,'PostgreSQL_executed':False,'business_approval':False,
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/ocr/test-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='artifact_sha256'}))

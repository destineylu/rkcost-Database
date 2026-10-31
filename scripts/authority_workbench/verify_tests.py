"""B3.3 HTML + service regression; earlier checkpoint reports stay frozen."""
import ast,hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
import django;django.setup()
from django.test.runner import DiscoverRunner
class Recorder(DiscoverRunner):
    def run_suite(self,suite,**kwargs):self.result=super().run_suite(suite,**kwargs);return self.result
runner=Recorder(verbosity=1)
assert runner.run_tests(['tests.pricing','tests.workbench','tests.catalog','tests.ocr','tests.parsers','tests.ingestion'])==0
assert not runner.result.skipped
files=sorted((ROOT/'backend').rglob('*.py'))+sorted((ROOT/'tests').rglob('*.py'))+sorted((ROOT/'scripts/authority_workbench').glob('*.py'))
for p in files:ast.parse(p.read_text(encoding='utf8'))
files+=sorted((ROOT/'backend/workbench/templates/workbench').glob('*.html'))+[ROOT/'backend/workbench/static/workbench/workbench.css']
report={'task':'T10-B3.3','tests_run':runner.result.testsRun,
    'new_authority_ui_tests':sum(isinstance(n,ast.FunctionDef) and n.name.startswith('test_') for n in ast.walk(ast.parse((ROOT/'tests/workbench/test_authority_ui.py').read_text(encoding='utf8')))),
    'failures':0,'errors':0,'skipped':0,'scope':'isolated memory SQLite + temporary controlled synthetic DOCX',
    'PostgreSQL_executed':False,'business_approval':False,
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/authority-workbench/test-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='artifact_sha256'}))

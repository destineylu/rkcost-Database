"""Full existing parser, authority, workbench and pricing regressions for T10 closing batch."""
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
files=sorted((ROOT/'backend').rglob('*.py'))+sorted((ROOT/'tests').rglob('*.py'))+sorted((ROOT/'scripts/price_workflow').glob('*.py'))
for p in files:ast.parse(p.read_text(encoding='utf8'))
files+=sorted((ROOT/'backend/workbench/templates/workbench').glob('*.html'))+[ROOT/'backend/workbench/static/workbench/workbench.css']
report={'task':'T10 closing engineering batch','tests_run':runner.result.testsRun,'failures':0,'errors':0,'skipped':0,
    'new_workflow_tests':sum(isinstance(n,ast.FunctionDef) and n.name.startswith('test_') for n in ast.walk(ast.parse((ROOT/'tests/pricing/test_workflow.py').read_text(encoding='utf8')))),
    'scope':'isolated memory SQLite and actual parsed synthetic DOCX/XLSX','PostgreSQL_executed':False,'human_business_acceptance':False,
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/price-workflow/test-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='artifact_sha256'}))

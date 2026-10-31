"""Full isolated regressions; do not overwrite earlier acceptance reports."""
import ast,hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
import django;django.setup()
from django.test.runner import DiscoverRunner
class Recorder(DiscoverRunner):
    def run_suite(self,suite,**kwargs):self.result=super().run_suite(suite,**kwargs);return self.result
runner=Recorder(verbosity=1)
assert runner.run_tests(['tests.pricing','tests.workbench','tests.catalog','tests.ocr','tests.parsers','tests.ingestion'])==0 and not runner.result.skipped
files=sorted((ROOT/'backend/pricing').glob('*.py'))+sorted((ROOT/'scripts/pricing_revisions').glob('*.py'))+sorted((ROOT/'tests/pricing').glob('*.py'))+[
    ROOT/'backend/core/models.py',ROOT/'backend/core/migrations/0005_price_draft_revision.py',ROOT/'backend/workbench/price_views.py',ROOT/'backend/workbench/draft_views.py',ROOT/'backend/workbench/urls.py',ROOT/'scripts/workbench/setup_demo.py']
for p in files:ast.parse(p.read_text(encoding='utf8'))
files+=sorted((ROOT/'backend/workbench/templates/workbench').glob('*.html'))+[ROOT/'backend/workbench/static/workbench/workbench.css']
new_tests=sum(isinstance(n,ast.FunctionDef) and n.name.startswith('test_') for n in ast.walk(ast.parse((ROOT/'tests/pricing/test_drafts.py').read_text(encoding='utf8'))))
report={'task':'T10-B2','tests_run':runner.result.testsRun,'new_draft_tests':new_tests,'failures':0,'errors':0,'skipped':0,
    'scope':'memory-only raw revisions, permission, idempotency, HTTP/CSRF and all T06–T10-B1 regressions','PostgreSQL_executed':False,'business_approval':False,
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/pricing-revisions/test-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8');print(json.dumps({k:v for k,v in report.items() if k!='artifact_sha256'}))

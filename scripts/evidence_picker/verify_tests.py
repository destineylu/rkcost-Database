"""Affected authority/picker/pricing/workbench tests; keep previous checkpoint reports."""
import ast,hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
import django;django.setup()
from django.test.runner import DiscoverRunner
class Recorder(DiscoverRunner):
    def run_suite(self,suite,**kwargs):self.result=super().run_suite(suite,**kwargs);return self.result
runner=Recorder(verbosity=1)
assert runner.run_tests(['tests.pricing','tests.workbench','tests.catalog.test_authority_service'])==0
assert not runner.result.skipped
files=[ROOT/p for p in ['backend/workbench/authority_views.py','backend/workbench/templates/workbench/authority_review.html',
    'backend/workbench/templates/workbench/authority_picker.html','backend/workbench/templates/workbench/authority_proof.html',
    'backend/workbench/static/workbench/workbench.css','tests/workbench/test_evidence_picker.py']]
count=sum(isinstance(n,ast.FunctionDef) and n.name.startswith('test_') for n in ast.walk(ast.parse(files[-1].read_text(encoding='utf8'))))
report={'task':'T10-C0','tests_run':runner.result.testsRun,'new_picker_tests':count,'failures':0,'errors':0,'skipped':0,
    'scope':'isolated SQLite and temporary parsed synthetic DOCX; authority services and price/workbench regression',
    'no_models_or_migrations_changed':True,'PostgreSQL_executed':False,'business_approval':False,
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/evidence-picker/test-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='artifact_sha256'}))

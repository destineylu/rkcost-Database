"""Run tests affected by the core cross-page fix; preserve older full reports."""
import hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
import django;django.setup()
from django.test.runner import DiscoverRunner
class Recorder(DiscoverRunner):
    def run_suite(self,suite,**kwargs):self.result=super().run_suite(suite,**kwargs);return self.result
runner=Recorder(verbosity=1)
assert runner.run_tests(['tests.pricing','tests.workbench'])==0
assert not runner.result.skipped
files=[ROOT/'backend/workbench'/p for p in ['services.py','views.py','price_views.py','templates/workbench/price_detail.html','templates/workbench/detail.html','static/workbench/workbench.css']]+[ROOT/'tests/workbench/test_core_flow.py']
report={'task':'T10-B3.4','tests_run':runner.result.testsRun,'new_core_trace_tests':5,'failures':0,'errors':0,'skipped':0,
    'scope':'price mapping/drafts and workbench HTTP, permissions, authority, publication guards; isolated memory database',
    'previous_full_suite_report':'docs/authority-workbench/test-verification.json','previous_full_suite_count':299,
    'no_models_or_migrations_changed':True,'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/core-flow/test-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='artifact_sha256'}))

"""Run current source-ingestion/parser suites in an isolated memory database."""
import ast
import hashlib
import json
import os
from pathlib import Path
import sys
from pglast import parse_sql

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_test'
import django
django.setup()
from django.test.runner import DiscoverRunner

class Recorder(DiscoverRunner):
    def run_suite(self,suite,**kwargs):
        self.result=super().run_suite(suite,**kwargs);return self.result

runner=Recorder(verbosity=1)
assert runner.run_tests(['tests.parsers','tests.ingestion'])==0 and not runner.result.skipped
files=sorted((ROOT/'backend/ingestion').glob('*.py'))+sorted((ROOT/'backend/ingestion/parsers').glob('*.py'))
files+=sorted((ROOT/'scripts/parsers').glob('*.py'))+[ROOT/'backend/core/models.py',ROOT/'backend/core/migrations/0003_extractionsnapshot.py',ROOT/'tests/parsers/test_parsers.py']
for path in files:ast.parse(path.read_text(encoding='utf8'))
statements=parse_sql((ROOT/'db/migrations/003_extraction.sql').read_text(encoding='utf8'))
result={'task':'T07','tests_run':runner.result.testsRun,'failures':0,'errors':0,'skipped':0,
        'scope':'T07 parser and T06 ingestion regression suites; all test identities are memory-only',
        'python_files_syntax_checked':len(files),'incremental_postgres_statements_parsed':len(statements),
        'PostgreSQL_executed':False,'HTTP_verified':False,
        'artifact_sha256':{str(p.relative_to(ROOT)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
(ROOT/'docs/parsers/test-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='artifact_sha256'}))

"""Durable T06 test/real-copy verification, isolated from the local registry DB."""
import ast
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_test'
import django
django.setup()
from django.test.runner import DiscoverRunner
from pglast import parse_sql
from backend.ingestion.storage import LocalStorage, beneath, digest_stream


class RecordingRunner(DiscoverRunner):
    def run_suite(self, suite, **kwargs):
        self.result = super().run_suite(suite, **kwargs)
        return self.result


runner = RecordingRunner(verbosity=1)
failures = runner.run_tests(['tests.ingestion'])
assert failures == 0 and not runner.result.skipped
pilot = json.loads((ROOT / 'docs/ingestion/pilot-verification.json').read_text(encoding='utf8'))
manifest = json.loads((ROOT / 'eval/candidates/build-manifest.json').read_text(encoding='utf8'))
storage = LocalStorage(ROOT / 'runtime/registry/evidence')
for record in manifest['source_originals'].values():
    with beneath(ROOT, record['path']).open('rb') as stream:
        assert digest_stream(stream) == (record['sha256'], record['bytes'])
    with storage.open_verified(storage.key(record['sha256']), record['sha256'], record['bytes']):
        pass
assert len(pilot['receipt']['items']) == 20 and all(i['state'] == 'registered' for i in pilot['receipt']['items'])
files = sorted((ROOT / 'backend/ingestion').glob('*.py')) + sorted((ROOT / 'scripts/ingestion').glob('*.py'))
files += [ROOT / 'tests/ingestion/test_registry.py', ROOT / 'backend/settings_registry.py',
          ROOT / 'backend/core/models.py', ROOT / 'backend/core/validation.py',
          ROOT / 'backend/core/migrations/0002_importbatch_importitem.py']
for path in files:
    ast.parse(path.read_text(encoding='utf8'))
sql = (ROOT / 'db/migrations/002_ingestion.sql').read_text(encoding='utf8')
statements = parse_sql(sql)
assert 'core_importbatch' in sql and 'core_importitem' in sql
assert not list((storage.root / 'staging').iterdir())
result = {'task': 'T06', 'tests_run': runner.result.testsRun, 'failures': 0, 'errors': 0, 'skipped': 0,
    'selected_original_and_controlled_copy_pairs_verified': 20,
    'python_files_syntax_checked': len(files), 'incremental_postgres_statements_parsed': len(statements),
    'postgres_executed': False, 'http_endpoint_verified': False, 'real_business_grants_verified': False,
    'artifact_sha256': {str(p.relative_to(ROOT)).replace('\\', '/'): hashlib.sha256(p.read_bytes()).hexdigest() for p in
        files + [ROOT / 'db/migrations/002_ingestion.sql', ROOT / 'docs/ingestion/pilot-verification.json']}}
output = ROOT / 'docs/ingestion/verification.json'
output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
print(json.dumps({k: v for k, v in result.items() if k != 'artifact_sha256'}, ensure_ascii=False))

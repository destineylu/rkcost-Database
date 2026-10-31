"""Validate the OpenAPI document, field mappings and generated PostgreSQL syntax."""
import ast
import argparse
import copy
import csv
import hashlib
import json
import os
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument('--output', default='docs/data-model/contract-verification.json')
args = parser.parse_args()
sys.path.insert(0, str(ROOT)); os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_test'
sys.stdout.reconfigure(encoding='utf8')
warnings.filterwarnings('ignore', category=DeprecationWarning)
import django
django.setup()
from django.apps import apps
from django.db.models import JSONField
from jsonschema import RefResolver
from openapi_spec_validator import validate
from openapi_schema_validator import OAS30Validator
from pglast import parse_sql

checks = []
def check(name, value):
    checks.append({'name':name, 'passed':bool(value)})
    if not value: raise AssertionError(name)

source = (ROOT / 'docs/api/openapi.yaml').read_text(encoding='utf8')
api = json.loads('\n'.join(s for s in source.splitlines() if not s.startswith('#')))
validate(api); check('OpenAPI 3.0 complete specification valid', True)
operations = [v for p in api['paths'].values() for v in p.values()]
check('all routes explicitly contract only', all(v['x-implementation-status'] == 'contract-only' for v in operations))
check('operation IDs unique', len({v['operationId'] for v in operations}) == len(operations))
for path, methods in api['paths'].items():
    for method, op in methods.items():
        if method != 'get':
            names = {p['name'] for p in op['parameters'] if p['in'] == 'header' and p['required']}
            check('mutation CSRF/idempotency contract ' + path, {'Idempotency-Key', 'X-CSRFToken'} <= names)
        check('source access/no existence leak errors ' + path, '404' in op['responses'])
validator = OAS30Validator(api['components']['schemas']['RequestInput'], resolver=RefResolver.from_schema(api))
good = {'intent':'framework_draft', 'raw_description':'synthetic request', 'quantity':None}
check('request null quantity valid', not list(validator.iter_errors(good)))
check('request explicit proposed zero valid', not list(validator.iter_errors({**good, 'quantity':'0'})))
for key, value in [('quantity', 1.5), ('quantity', 'NaN'), ('quantity', 'Infinity'), ('quantity', '1e3'),
                   ('quantity_state', 'confirmed'), ('business_approved', True), ('actor_id', 'fake'),
                   ('attributes', {'DN': {'value':'DN20', 'state':'confirmed'}})]:
    check('API refuses client-authority/invalid numeric ' + key + ':' + str(value), bool(list(validator.iter_errors({**good, key:value}))))
check('simple unconfirmed input attribute accepted', not list(validator.iter_errors({**good, 'attributes':{'DN':{'value':'DN20'}}})))
check('no runtime endpoints mistaken for implementation', 'urlpatterns = []' in (ROOT / 'backend/urls.py').read_text(encoding='utf8'))

with (ROOT / 'docs/data-model/field-map.csv').open(encoding='utf-8-sig', newline='') as f:
    mappings = list(csv.DictReader(f))
with (ROOT / 'docs/domain/field-dictionary.csv').open(encoding='utf-8-sig', newline='') as f:
    original = list(csv.DictReader(f))
check('all 63 conceptual fields mapped exactly once', {r['concept'] for r in mappings} == {r['entity']+'.'+r['field'] for r in original} and len(mappings) == 63)
for row in mappings:
    for path in row['model_path'].split('; '):
        parts = path.split('.'); model = apps.get_model('core', parts[0]); valid = True
        for i, part in enumerate(parts[1:]):
            field = model._meta.get_field(part)
            if isinstance(field, JSONField): break  # Remaining names are explicitly documented JSON slots.
            if i != len(parts[1:])-1:
                if not field.is_relation: valid = False; break
                model = field.related_model
        check('mapped model path ' + path, valid)
sql = '\n'.join(p.read_text(encoding='utf8') for p in sorted((ROOT / 'db/migrations').glob('*.sql')))
statements = parse_sql(sql)
check('PostgreSQL SQL parses', len(statements) > 0)
check('precision and JSONB use PostgreSQL native types', 'numeric(28, 10)' in sql and 'jsonb' in sql)
check('SQL mirror labels prerequisite and nonexecution', 'DO NOT EDIT' in sql and 'not executed' in sql and 'auth/contenttypes' in sql)
for model in apps.get_app_config('core').get_models():
    check('SQL contains model table ' + model.__name__, f'CREATE TABLE "{model._meta.db_table}"' in sql)
for p in ['backend/core/models.py', 'backend/core/validation.py', 'scripts/model/map_candidates.py',
          'scripts/model/export_schema.py', 'scripts/model/verify_model.py', 'scripts/model/build_api_contract.py', 'scripts/model/build_field_map.py']:
    ast.parse((ROOT / p).read_text(encoding='utf8')); check('script syntax ' + p, True)
models = list(apps.get_app_config('core').get_models())
report = {'checks_passed':len(checks), 'checks':checks, 'core_models':len(models), 'conceptual_fields':len(mappings),
          'openapi_operations':len(operations), 'openapi_component_schemas':len(api['components']['schemas']),
          'postgres_statements_parsed':len(statements), 'postgres_execution_verified':False,
          'artifact_sha256':{p:hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in ['backend/core/models.py', 'backend/core/migrations/0001_initial.py', 'db/migrations/001_core.sql', 'docs/api/openapi.yaml', 'docs/data-model/field-map.csv'] +
                            [str(p.relative_to(ROOT)).replace('\\', '/') for p in sorted((ROOT / 'db/migrations').glob('*.sql')) if p.name != '001_core.sql']}}
(ROOT / args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k not in ['checks','artifact_sha256']}))

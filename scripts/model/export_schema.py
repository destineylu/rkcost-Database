"""Generate PostgreSQL SQL and field dictionary from the authoritative Django migration."""
import csv
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument('--migration', default='0001_initial')
parser.add_argument('--sql-output', default='db/migrations/001_core.sql')
parser.add_argument('--fields-output', default='docs/data-model/schema-fields.csv')
args = parser.parse_args()
sys.path.insert(0, str(ROOT)); os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_test'
import django
django.setup()
from django.apps import apps
from django.db import connections
from django.db.migrations.loader import MigrationLoader
from django.db.backends.postgresql.base import DatabaseWrapper

loader = MigrationLoader(None)
migration = loader.disk_migrations[('core', args.migration)]
migration.atomic = False  # Offline collection only; SQL mirror supplies BEGIN/COMMIT.
state = loader.project_state([('core', args.migration)], at_end=False)
connection = DatabaseWrapper({'ENGINE': 'django.db.backends.postgresql', 'NAME': 'offline_schema_export',
                              'USER': '', 'PASSWORD': '', 'HOST': '', 'PORT': '', 'OPTIONS': {},
                              'TIME_ZONE': 'UTC', 'CONN_MAX_AGE': 0, 'CONN_HEALTH_CHECKS': False, 'AUTOCOMMIT': True}, alias='offline_schema_export')
# Target syntax capability; no connection or deployment claimed.
connection.pg_version = 170000
connections['offline_schema_export'] = connection
with connection.schema_editor(collect_sql=True, atomic=False) as editor:
    state = migration.apply(state, editor, collect_sql=True)
sql = f'-- GENERATED from backend/core/migrations/{args.migration}.py; DO NOT EDIT.\n'
sql += '-- Target PostgreSQL 17; SQL export does not execute on PostgreSQL.\n'
sql += '-- Prerequisite: Django auth/contenttypes migrations. Apply with Django migrate, not this mirror.\n'
sql += 'BEGIN;\n' + '\n'.join(editor.collected_sql) + '\nCOMMIT;\n'
(ROOT / 'db/migrations').mkdir(parents=True, exist_ok=True)
(ROOT / args.sql_output).write_text(sql, encoding='utf8')
(ROOT / 'docs/data-model').mkdir(parents=True, exist_ok=True)
fields = []
models = list(state.apps.get_app_config('core').get_models())
for model in models:
    for field in model._meta.get_fields():
        if not field.concrete and not field.many_to_many:
            continue
        if field.auto_created and not field.concrete:
            continue
        fields.append({'entity': model.__name__, 'table': model._meta.db_table, 'field': field.name,
                       'type': field.get_internal_type(), 'null': field.null, 'blank': field.blank,
                       'target': field.related_model.__name__ if field.is_relation else '',
                       'unique': field.unique, 'precision': f'{field.max_digits},{field.decimal_places}' if hasattr(field, 'max_digits') else '',
                       'choices': json.dumps(list(field.choices or []), ensure_ascii=False)})
with (ROOT / args.fields_output).open('w', encoding='utf-8-sig', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=list(fields[0])); writer.writeheader(); writer.writerows(fields)
print(json.dumps({'models': len(models), 'fields': len(fields), 'SQL_statements_collected': len(editor.collected_sql)}))

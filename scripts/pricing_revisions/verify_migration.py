"""Temporary SQLite build, backward/forward migration and old-row preservation."""
import json,os,sys,tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
import django;django.setup()
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.apps import apps
with tempfile.TemporaryDirectory() as folder:
    connection.close();connection.settings_dict['NAME']=str(Path(folder)/'synthetic-migration.sqlite3')
    executor=MigrationExecutor(connection);old=[('core','0004_catalog_links')];new=[('core','0005_price_draft_revision')]
    executor.migrate(old);Asset=executor.loader.project_state(old).apps.get_model('core','SourceAsset')
    asset=Asset.objects.create(sha256='a'*64,size_bytes=1,extension='.xlsx')
    executor=MigrationExecutor(connection);executor.migrate(new)
    assert 'core_pricedraftrevision' in connection.introspection.table_names()
    with connection.cursor() as cursor:cursor.execute('SELECT count(*) FROM core_pricedraftrevision');assert cursor.fetchone()[0]==0
    executor=MigrationExecutor(connection);executor.migrate(old)
    assert 'core_pricedraftrevision' not in connection.introspection.table_names() and Asset.objects.filter(pk=asset.pk).count()==1
    executor=MigrationExecutor(connection);executor.migrate(new)
    assert Asset.objects.filter(pk=asset.pk).count()==1
    with connection.cursor() as cursor:cursor.execute('PRAGMA integrity_check');assert cursor.fetchone()[0]=='ok'
    connection.close()
models=list(apps.get_app_config('core').get_models())
report={'task':'T10-B2','temporary_sqlite_build_rollback_rebuild':True,'synthetic_preexisting_row_preserved':True,
    'core_models':len(models),'core_fields':sum(len(m._meta.fields)+len(m._meta.many_to_many) for m in models),'concrete_fields':sum(len(m._meta.concrete_fields) for m in models),'new_models':1,'new_model_fields':len(apps.get_model('core','PriceDraftRevision')._meta.concrete_fields),
    'real_registry_accessed':False,'PostgreSQL_executed':False,'business_approval':False}
(ROOT/'docs/pricing-revisions/migration-sandbox-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps(report))

"""Rehearse the current additive migrations and rollback on disposable copies."""
import os,json,sqlite3,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/full-compliance';TMP=ROOT/'tmp/full-compliance-migrations';TMP.mkdir(exist_ok=True)
baseline=OUT/'private-backups/registry-before.sqlite3'
def clone(source,target):
    a=sqlite3.connect(source);b=sqlite3.connect(target);a.backup(b);a.close();b.close()
clone(baseline,TMP/'migrated.sqlite3')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
from django.conf import settings
settings.DATABASES['default']['NAME']=TMP/'migrated.sqlite3';settings.WORKBENCH_MODE='registry';settings.WORKBENCH_ROOT=TMP
import django;django.setup()
from django.core.management import call_command
call_command('migrate',verbosity=0)
def fingerprint(db):
    c=sqlite3.connect(db);result={}
    for (table,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        rows=list(c.execute('SELECT * FROM "'+table+'" ORDER BY rowid'));result[table]={'count':len(rows),'sha256':hashlib.sha256(json.dumps(rows,default=str,ensure_ascii=False).encode()).hexdigest()}
    assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok';assert not c.execute('PRAGMA foreign_key_check').fetchall();c.close();return result
before=fingerprint(baseline);after=fingerprint(TMP/'migrated.sqlite3');allowed=['django_migrations','django_content_type','auth_permission']
unexpected=[table for table in before if before[table]!=after[table] and table not in allowed];assert not unexpected,unexpected
clone(baseline,TMP/'rollback-restored.sqlite3');assert fingerprint(TMP/'rollback-restored.sqlite3')==before
report={'migration_rehearsal_passed':True,'rollback_copy_restore_passed':True,'integrity_check':'ok','foreign_key_errors':0,
    'new_tables':[t for t in after if t not in before],'expected_metadata_changes':{t:{'before':before[t]['count'],'after':after[t]['count']} for t in allowed},
    'all_existing_business_and_user_permission_links_preserved':True,'unexpected_changed_tables':unexpected}
(OUT/'migration-rehearsal.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))

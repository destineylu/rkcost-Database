import json,sqlite3,tempfile,io,logging
from pathlib import Path
from unittest.mock import patch
from django.test import SimpleTestCase,TestCase
from backend.operations.backup import create_backup,restore,digest,safe_relative
from backend.operations.logging import SafeFormatter


class BackupTests(SimpleTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.source=self.root/'source';self.source.mkdir();self.file=self.source/'contract.txt';self.file.write_text('SYNTHETIC NOT REAL CONTRACT',encoding='utf-8')
        self.db=self.source/'database.sqlite3';c=sqlite3.connect(self.db);c.execute('create table fixture (id integer primary key,value text)');c.execute("insert into fixture(value) values('not approved')");c.commit();c.close()
        self.store=self.root/'store'
    def save(self):
        return create_backup(self.db,self.store,[{'root':'original','relative_path':'contract.txt','source':self.file,'sha256':digest(self.file)}],roots={'original':self.source})
    def test_restore_is_verified_new_directory_and_never_overwrites(self):
        snap,_=self.save();dest=self.root/'restore';r=restore(snap,dest)
        self.assertEqual(r['restored_files'],1);self.assertEqual((dest/'original/contract.txt').read_bytes(),self.file.read_bytes())
        with self.assertRaisesRegex(ValueError,'must_not_exist'):restore(snap,dest)
    def test_corrupt_object_rejected_before_restore_writes(self):
        snap,manifest=self.save();sha=manifest['files'][0]['sha256'];(self.store/'objects'/sha[:2]/sha).write_text('corrupt')
        with self.assertRaises(ValueError):restore(snap,self.root/'dest')
        self.assertFalse((self.root/'dest').exists())
    def test_repeated_backup_reuses_content_and_never_changes_source(self):
        first,_=self.save();second,_=self.save();self.assertNotEqual(first,second)
        self.assertEqual(len([p for p in (self.store/'objects').rglob('*') if p.is_file()]),1)
        self.assertEqual(self.file.read_text(),'SYNTHETIC NOT REAL CONTRACT')
    def test_traversal_and_absolute_restore_paths_rejected(self):
        for value in ['../outside','C:/outside','/outside','a\\outside','a/../b','a//b']:
            with self.assertRaises(ValueError):safe_relative(value)
    def test_overlapping_backup_store_rejected(self):
        with self.assertRaisesRegex(ValueError,'overlaps'):create_backup(self.db,self.source/'backup',[],roots={'original':self.source})
    def test_changed_frozen_source_does_not_publish_latest(self):
        with self.assertRaisesRegex(ValueError,'sha_changed'):
            create_backup(self.db,self.store,[{'root':'original','relative_path':'contract.txt','source':self.file,'sha256':'a'*64}],roots={'original':self.source})
        self.assertFalse((self.store/'latest.json').exists())
    def test_exception_formatter_does_not_include_secret_value(self):
        record=logging.LogRecord('test',logging.ERROR,'',0,'failure',(),None)
        try:raise ValueError('SENSITIVE_VALUE')
        except ValueError:
            import sys
            record.exc_info=sys.exc_info()
        text=SafeFormatter().format(record);self.assertNotIn('SENSITIVE_VALUE',text);self.assertIn('ValueError',text)


class HealthTests(TestCase):
    def test_operational_status_requires_actual_administrator(self):
        from django.contrib.auth import get_user_model
        actor=get_user_model().objects.create_user('ops-readonly')
        self.client.force_login(actor);self.assertEqual(self.client.get('/ops/status/').status_code,403)
        actor.is_superuser=True;actor.save();self.assertEqual(self.client.get('/ops/status/').status_code,200)
    def test_loopback_health_exposes_no_database_path_or_user_data(self):
        r=self.client.get('/ops/health/');self.assertEqual(r.status_code,200)
        self.assertEqual(r.json(),{'service':'rongke-workbench','status':'ok'})
    def test_foreign_client_blocked(self):
        self.assertEqual(self.client.get('/ops/health/',REMOTE_ADDR='192.0.2.1').status_code,403)
    def test_database_failure_is_generic_and_not_healthy(self):
        with patch('backend.operations.views.connection.cursor',side_effect=RuntimeError('SENSITIVE_PATH')):
            r=self.client.get('/ops/health/')
        self.assertEqual(r.status_code,503);self.assertNotIn(b'SENSITIVE',r.content)

import importlib.util
import json
import sqlite3
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'workbench' / 'prepare_preview.py'
spec = importlib.util.spec_from_file_location('prepare_preview', SCRIPT)
prepare_preview = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare_preview)


def make_database(path, password_hash, note):
    connection = sqlite3.connect(path)
    connection.execute('create table auth_user (username text, password text)')
    connection.execute('create table marker (note text)')
    connection.execute("insert into auth_user values ('RK', ?)", (password_hash,))
    connection.execute('insert into marker values (?)', (note,))
    connection.commit()
    connection.close()


def marker(path):
    connection = sqlite3.connect(path)
    try:
        return connection.execute('select note from marker').fetchone()[0]
    finally:
        connection.close()


class PreviewDatabaseTests(SimpleTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.database = self.root / 'registry-preview.sqlite3'
        source = self.root / 'source'
        source.mkdir()
        make_database(source / 'registry.sqlite3', 'formal-hash', 'formal')
        for name, value in (('PREVIEW', self.root), ('DATABASE', self.database), ('SOURCE', source),
                            ('RUNTIME', self.root / 'runtime'), ('LOGIN', self.root / 'login.json')):
            patcher = mock.patch.object(prepare_preview, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_main(self, *arguments):
        with (mock.patch.object(prepare_preview.sys, 'argv', ['prepare_preview.py', *arguments]),
              mock.patch.object(prepare_preview, 'load_django'),
              mock.patch.object(prepare_preview, 'report_login')):
            prepare_preview.main()

    def run_refresh(self, answer):
        with (mock.patch.object(prepare_preview, 'serving', return_value=False),
              mock.patch('builtins.input', return_value=answer),
              mock.patch('sys.stdout', new_callable=StringIO)):
            return prepare_preview.refresh_database()

    def test_normal_start_keeps_the_database(self):
        make_database(self.database, 'preview-hash', 'preview')
        before = self.database.read_bytes()
        with mock.patch('sys.stdout', new_callable=StringIO):
            self.run_main()
        self.assertEqual(self.database.read_bytes(), before)

    def test_missing_database_is_not_rebuilt_without_refresh(self):
        with self.assertRaises(SystemExit):
            self.run_main()
        self.assertFalse(self.database.exists())

    def test_refresh_needs_the_typed_confirmation(self):
        make_database(self.database, 'preview-hash', 'preview')
        with self.assertRaises(SystemExit):
            self.run_refresh('yes')
        self.assertEqual(marker(self.database), 'preview')
        self.assertEqual(list(self.root.glob('*before-refresh*')), [])

    def test_refresh_refuses_while_serving(self):
        make_database(self.database, 'preview-hash', 'preview')
        with mock.patch.object(prepare_preview, 'serving', return_value=True), self.assertRaises(SystemExit):
            prepare_preview.refresh_database()
        self.assertEqual(marker(self.database), 'preview')

    def test_refresh_backs_up_and_returns_the_old_password(self):
        make_database(self.database, 'preview-hash', 'preview')
        kept = self.run_refresh('RESET')
        self.assertEqual(kept, 'preview-hash')
        self.assertEqual(marker(self.database), 'formal')
        saved = list(self.root.glob('*before-refresh*'))
        self.assertEqual(len(saved), 1)
        self.assertEqual(marker(saved[0]), 'preview')


class PreviewLoginTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.login = Path(folder.name) / 'login.json'
        patcher = mock.patch.object(prepare_preview, 'LOGIN', self.login)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create_user('RK', password='first-password')

    def report(self):
        with mock.patch('sys.stdout', new_callable=StringIO) as output:
            prepare_preview.report_login()
        return output.getvalue()

    def test_report_never_changes_the_password(self):
        self.login.write_text(json.dumps({'password': 'other-password'}), encoding='utf-8')
        before = self.user.password
        self.assertIn('已过期', self.report())
        self.user.refresh_from_db()
        self.assertEqual(self.user.password, before)

    def test_report_confirms_a_matching_login_file(self):
        self.login.write_text(json.dumps({'password': 'first-password'}), encoding='utf-8')
        self.assertIn('preview-login.json', self.report())

    def test_set_password_updates_the_account_and_drops_the_plaintext(self):
        self.login.write_text(json.dumps({'password': 'first-password'}), encoding='utf-8')
        with (mock.patch.object(prepare_preview, 'read_password', return_value='second-password'),
              mock.patch('sys.stdout', new_callable=StringIO)):
            prepare_preview.set_password()
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('second-password'))
        self.assertNotIn('password', json.loads(self.login.read_text(encoding='utf-8')))
        self.assertIn('请用你设置的密码', self.report())

    def test_short_password_is_refused(self):
        with mock.patch.object(prepare_preview, 'read_password', return_value='short'), self.assertRaises(SystemExit):
            prepare_preview.set_password()
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('first-password'))

    def test_carried_password_survives_a_refresh(self):
        kept = User.objects.get(username='RK').password
        User.objects.filter(username='RK').update(password='formal-hash')
        prepare_preview.apply_password(kept)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('first-password'))
        self.assertFalse(self.login.exists())

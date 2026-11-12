"""NAS demo delivery: fail-closed and Compose static tests, no container is started."""
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase

from scripts.deployment import nas_demo


class NasDemoSafetyTests(SimpleTestCase):
    def test_unmarked_nonempty_volume_is_never_initialized(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'business-registry.sqlite3').write_bytes(b'untouched')
            with mock.patch.object(nas_demo, 'DATA', root), mock.patch.dict(os.environ, {
                    'RONGKE_NAS_DEMO_ONLY': '1', 'RONGKE_NAS_DATA': '/data'}):
                with self.assertRaises(SystemExit):
                    nas_demo.bootstrap()
            self.assertEqual((root / 'business-registry.sqlite3').read_bytes(), b'untouched')
            self.assertFalse((root / 'private').exists())

    def test_demo_secrets_are_created_only_once(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / 'private' / 'session.key'
            nas_demo.secure_file(file, 'safe-secret')
            nas_demo.secure_file(file, 'must-not-overwrite')
            self.assertEqual(file.read_text(encoding='ascii'), 'safe-secret')

    def test_public_nas_settings_require_an_explicit_isolated_marker(self):
        project = Path(__file__).resolve().parents[2]
        executable = Path(os.environ.get('PYTHON', os.sys.executable))
        env = dict(os.environ, RONGKE_NAS_DEMO_ONLY='0')
        result = subprocess.run(
            [str(executable), 'manage.py', 'check', '--settings=backend.settings_nas_demo'],
            cwd=project, env=env, capture_output=True, text=True, timeout=25)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('RONGKE_NAS_DEMO_ONLY', result.stderr)

    def test_build_context_does_not_send_original_documents_to_docker(self):
        root = Path(__file__).resolve().parents[2]
        ignore = (root / '.dockerignore').read_text(encoding='utf8').splitlines()
        self.assertEqual(ignore[2], '*')
        for entry in ('融科/', 'runtime/', 'tmp/', 'data/', '.venv/', '**/*.key', '**/*.sqlite3*'):
            self.assertIn(entry, ignore)
        self.assertIn('!backend/**', ignore)
        self.assertIn('!scripts/ingest_native_reorganized_excel.py', ignore)
        image_recipe = (root / 'Dockerfile.nas-demo').read_text(encoding='utf8')
        self.assertIn('scripts/ingest_native_reorganized_excel.py', image_recipe)
        self.assertIn('fonts-noto-cjk', image_recipe)

    def test_compose_contains_private_volume_no_public_port_binding(self):
        import json
        project = Path(__file__).resolve().parents[2]
        result = subprocess.run(
            ['docker', 'compose', '-f', str(project / 'compose.nas-demo.yml'),
             'config', '--format', 'json'],
            cwd=project, capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stderr)
        svc = json.loads(result.stdout)['services']['rongke-demo']
        self.assertEqual(svc['ports'][0]['host_ip'], '127.0.0.1')
        self.assertTrue(svc['read_only'])
        self.assertEqual(svc['environment']['RONGKE_NAS_DEMO_ONLY'], '1')
        self.assertEqual(svc['volumes'][0]['target'], '/data')
        self.assertEqual(svc['volumes'][0]['type'], 'volume')

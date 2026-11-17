import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from django.http import HttpResponse
from django.test import SimpleTestCase, RequestFactory, override_settings
from backend.ingestion.source_paths import local_original, _nas_paths
from backend.workbench.nas_middleware import NasBusinessHeaders

class NasBusinessSafetyTests(SimpleTestCase):
    def test_windows_identity_maps_without_rewriting_record(self):
        with tempfile.TemporaryDirectory() as d:
            mapping = Path(d)/'paths.json'
            mapping.write_text(json.dumps({'d:\\source\\a.xlsx':'/originals/a.xlsx'}))
            _nas_paths.cache_clear()
            with override_settings(NAS_SOURCE_PATH_MAP=mapping):
                self.assertEqual(local_original('D:/source/a.xlsx'), Path('/originals/a.xlsx'))
                self.assertNotEqual(local_original('D:/source/a.xlsx',consolidated=False), Path('/originals/a.xlsx'))
            _nas_paths.cache_clear()

    @override_settings(ALLOWED_HOSTS=['nas.local'])
    def test_host_rejected_before_view(self):
        mw = NasBusinessHeaders(lambda r: HttpResponse('private'))
        response = mw(RequestFactory().get('/',HTTP_HOST='attacker.local'))
        self.assertEqual(response.status_code,400)

    def test_desktop_helpers_are_blocked_for_every_user(self):
        mw = NasBusinessHeaders(lambda r: HttpResponse())
        request = RequestFactory().post('/')
        request.resolver_match = SimpleNamespace(url_name='contract_file_open')
        self.assertEqual(mw.process_view(request,None,[],{}).status_code,403)

"""Original document search: use the authorized existing source ledger, no OCR."""
import hashlib
import io
import json
import os
from unittest import skipUnless
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.utils import timezone

from backend.core.models import SourceAsset, SourceGrant, SourceOccurrence
from backend.workbench import navigation
from backend.workbench.data_progress import ledger_rows
from tests.workbench.test_function_integration import FunctionIntegrationTests


@override_settings(WORKBENCH_MODE='registry')
class ContractSearchTests(TestCase):
    def setUp(self):
        FunctionIntegrationTests.setUp(self)
        source_root = patch('backend.workbench.contract_search_views.SOURCE_HOME', self.root)
        source_root.start()
        self.addCleanup(source_root.stop)

    def write_coverage(self):
        directory = self.root / 'data-completion'
        directory.mkdir(exist_ok=True)
        records = []
        for name, content in (
            ('A座合同签字扫描.pdf', b'%PDF-1.4\nsigned'),
            ('A座施工图纸.dwg', b'AC1015'),
            ('B座施工合同.docx', b'original docx'),
            ('旧项目资料包.rar', b'Rar!'),
            ('办公照片.jpg', b'photo'),
        ):
            source = self.root / name
            source.write_bytes(content)
            records.append(dict(
                path=str(source), suffix=source.suffix,
                sha256=hashlib.sha256(content).hexdigest(),
                registry_present=True,
                technical_status='SUPPORTING_ATTACHMENT_REGISTERED_NOT_PRICE_APPROVED',
            ))
        (directory / 'main-coverage.json').write_text(json.dumps(records, ensure_ascii=False), encoding='utf8')
        return records

    def test_new_core_menu_and_query_by_filename_directory_type(self):
        self.write_coverage()
        response = self.client.get('/contract-search/?q=A座%20合同')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['nav_module']['key'], 'data')
        self.assertEqual(response.context['page'].paginator.count, 1)
        self.assertContains(response, 'A座合同签字扫描.pdf')
        self.assertNotContains(response, 'B座施工合同.docx')
        self.assertContains(response, '本机打开原件')
        self.assertIn('资料检索', [t['label'] for t in response.context['nav_tabs'] if t['active']])
        for kind, name in (
            ('pdf', 'A座合同签字扫描.pdf'),
            ('drawing', 'A座施工图纸.dwg'),
            ('word', 'B座施工合同.docx'),
            ('archive', '旧项目资料包.rar'),
            ('image', '办公照片.jpg'),
            ('excel', 'RK-F-GC-2026-999-测试.xlsx'),
        ):
            result = self.client.get('/contract-search/', {'kind': kind})
            self.assertContains(result, name)
            self.assertGreaterEqual(result.context['page'].paginator.count, 1)
        self.assertEqual(self.client.get('/contract-search/', {'q': '不存在的合同'}).context['page'].paginator.count, 0)
        self.assertEqual(self.client.get('/contract-search/?kind=pdf').context['page'].paginator.count, 1)

    def test_native_open_preserves_contract_search_return_and_hash_verification(self):
        records = self.write_coverage()
        row = next(r for r in ledger_rows(self.actor) if r['path'] == records[0]['path'])
        target = '/contract-search/files/' + row['file_key'] + '/open/'
        back = '/contract-search/?q=A%E5%BA%A7&kind=pdf'
        with patch('backend.workbench.contract_search_views.native_open') as opener:
            response = self.client.post(target, {'return_to': back}, HTTP_HOST='127.0.0.1:8899')
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, back)
            opener.assert_called_once()
            self.assertEqual(opener.call_args.args[1], records[0]['sha256'])

        Path(records[0]['path']).write_bytes(b'altered')
        with patch('backend.workbench.contract_search_views.native_open') as opener:
            self.assertEqual(self.client.post(target, {'return_to': back}, HTTP_HOST='127.0.0.1:8899').status_code, 302)
            opener.assert_not_called()

    def test_search_and_open_do_not_expand_source_grants(self):
        records = self.write_coverage()
        reader = get_user_model().objects.create_user('lookup_reader')
        self.client.force_login(reader)
        self.assertEqual(self.client.get('/contract-search/').status_code, 403)
        self.client.logout()

        codes = ['view_nativeexcelpricecandidate', 'view_nativeexcelpartialpriceevidence',
                 'view_excelpriceintake', 'view_machinepriceintake']
        reader.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='core', codename__in=codes))
        asset = SourceAsset.objects.create(
            sha256=records[0]['sha256'], size_bytes=17, extension='.pdf')
        occurrence = SourceOccurrence.objects.create(
            asset=asset, registry_namespace='contract-search-test',
            registry_id='scoped-pdf', original_path=records[0]['path'])
        grant = SourceGrant.objects.create(user=reader, occurrence=occurrence)
        self.client.force_login(reader)
        result = self.client.get('/contract-search/')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.context['page'].paginator.count, 1)
        self.assertContains(result, 'A座合同签字扫描.pdf')
        self.assertNotContains(result, 'B座施工合同.docx')
        row = ledger_rows(reader)[0]
        target = '/contract-search/files/' + row['file_key'] + '/open/'
        with patch('backend.workbench.contract_search_views.native_open') as opener:
            self.assertEqual(self.client.post(target,
                {'return_to': '/contract-search/'}, HTTP_HOST='127.0.0.1:8899').status_code, 302)
            opener.assert_called_once()
        grant.revoked_at = timezone.now()
        grant.save()
        self.assertEqual(self.client.get('/contract-search/').context['page'].paginator.count, 0)
        self.assertEqual(self.client.post(target,
            {'return_to': '/contract-search/'}, HTTP_HOST='127.0.0.1:8899').status_code, 404)

    def test_search_real_folder_first_and_open_in_explorer(self):
        records = self.write_coverage()
        home = self.root / '融科'
        folder = home / '融科2025-2026合同成本' / 'A座装修改造' / '001 10层卫生间样板'
        folder.mkdir(parents=True)
        attachment = folder / '卫生间施工合同.pdf'
        content = b'%PDF-1.4\\noriginal'
        attachment.write_bytes(content)
        records.append({
            'path': str(attachment), 'suffix': '.pdf',
            'sha256': hashlib.sha256(content).hexdigest(),
            'registry_present': True,
            'technical_status': 'SUPPORTING_ATTACHMENT_REGISTERED_NOT_PRICE_APPROVED',
        })
        (self.root / 'data-completion' / 'main-coverage.json').write_text(
            json.dumps(records, ensure_ascii=False), encoding='utf8')
        # A separate directory need not have OCR rows or entries in the ledger.
        unindexed = home / 'A座装修改造' / '002 卫生间维修工程'
        unindexed.mkdir(parents=True)
        (unindexed / '未登记合同.doc').write_bytes(b'original')
        with (patch('backend.workbench.contract_search_views.SOURCE_HOME', home),
              patch('backend.ingestion.source_paths.SOURCE_HOME', home)):
            result = self.client.get('/contract-search/', {'q': '卫生间'}, HTTP_HOST='127.0.0.1:8899')
            self.assertEqual(result.status_code, 200)
            self.assertContains(result, '相关文件夹')
            self.assertContains(result, '001 10层卫生间样板')
            self.assertContains(result, '002 卫生间维修工程')
            self.assertContains(result, '在资源管理器打开')
            self.assertContains(result, '卫生间施工合同.pdf')
            self.assertGreaterEqual(result.context['folder_count'], 2)
            matching = next(f for f in result.context['folder_page'] if f['name'] == folder.name)
            view = self.client.get('/contract-search/', {'folder': matching['key']}, HTTP_HOST='127.0.0.1:8899')
            self.assertEqual(view.context['page'].paginator.count, 1)
            self.assertContains(view, '卫生间施工合同.pdf')
            with patch('backend.workbench.contract_search_views.native_open_folder') as opener:
                url = f"/contract-search/folders/{matching['key']}/open/"
                opened = self.client.post(url, {'return_to': '/contract-search/?q=卫生间'},
                                          HTTP_HOST='127.0.0.1:8899')
                self.assertEqual(opened.status_code, 302)
                self.assertEqual(opened.url, '/contract-search/?q=%E5%8D%AB%E7%94%9F%E9%97%B4')
                opener.assert_called_once_with(folder.resolve())
                self.assertEqual(self.client.post(url, REMOTE_ADDR='192.168.1.2',
                    HTTP_HOST='127.0.0.1:8899').status_code, 403)
                self.assertEqual(self.client.post('/contract-search/folders/invalid/open/',
                    HTTP_HOST='127.0.0.1:8899').status_code, 404)
            # Files absent from the imported ledger remain searchable for RK.
            missing = self.client.get('/contract-search/', {'q': '未登记合同'},
                                      HTTP_HOST='127.0.0.1:8899')
            self.assertContains(missing, '未登记合同.doc')
            self.assertContains(missing, '未登记入库')
            unregistered = next(r for r in missing.context['page'] if r['file_name'] == '未登记合同.doc')
            target = f"/contract-search/unregistered/{unregistered['file_key']}/open/"
            with patch('backend.workbench.contract_search_views.native_open') as opener:
                opened = self.client.post(target, {'return_to': '/contract-search/?q=未登记合同'},
                                          HTTP_HOST='127.0.0.1:8899')
                self.assertEqual(opened.status_code, 302)
                opener.assert_called_once_with((unindexed / '未登记合同.doc').resolve(),
                                               hashlib.sha256(b'original').hexdigest())
                self.assertEqual(self.client.post(target, REMOTE_ADDR='192.168.1.2',
                    HTTP_HOST='127.0.0.1:8899').status_code, 403)

    def test_restricted_user_sees_granted_folders_but_cannot_open_explorer(self):
        self.write_coverage()
        home = self.root / '融科'
        folder = home / '卫生间工程'
        folder.mkdir(parents=True)
        public = folder / '可查看合同.pdf'
        private = folder / '无权限合同.docx'
        public.write_bytes(b'public')
        private.write_bytes(b'private')
        reader = get_user_model().objects.create_user('folder_reader')
        codes = ['view_nativeexcelpricecandidate', 'view_nativeexcelpartialpriceevidence',
                 'view_excelpriceintake', 'view_machinepriceintake']
        reader.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='core', codename__in=codes))
        asset = SourceAsset.objects.create(sha256=hashlib.sha256(b'public').hexdigest(),
                                           size_bytes=6, extension='.pdf')
        occurrence = SourceOccurrence.objects.create(
            asset=asset, registry_namespace='folder-scope',
            registry_id='public', original_path=str(public))
        grant = SourceGrant.objects.create(user=reader, occurrence=occurrence)
        self.client.force_login(reader)
        with patch('backend.workbench.contract_search_views.SOURCE_HOME', home):
            result = self.client.get('/contract-search/', {'q': '卫生间'}, HTTP_HOST='127.0.0.1:8899')
            self.assertEqual(result.status_code, 200)
            self.assertContains(result, '卫生间工程')
            self.assertNotContains(result, '在资源管理器打开')
            self.assertNotContains(result, '无权限合同.docx')
            folder_result = list(result.context['folder_page'])[0]
            target = f"/contract-search/folders/{folder_result['key']}/open/"
            with patch('backend.workbench.contract_search_views.native_open_folder') as opener:
                self.assertEqual(self.client.post(target, HTTP_HOST='127.0.0.1:8899').status_code, 403)
                opener.assert_not_called()
            view = self.client.get('/contract-search/', {'folder': folder_result['key']})
            self.assertEqual(view.context['page'].paginator.count, 1)
            self.assertContains(view, '可查看合同.pdf')
            self.assertNotContains(view, '无权限合同.docx')
            grant.revoked_at = timezone.now()
            grant.save()
            self.assertEqual(self.client.get('/contract-search/', {'q': '卫生间'}).context['folder_count'], 0)
            self.assertEqual(self.client.get('/contract-search/', {'folder': folder_result['key']}).status_code, 404)

    @skipUnless(os.name == 'nt', 'Windows desktop helper; NAS uses the tested permission library')
    def test_desktop_helper_opens_original_folder_not_file(self):
        import time
        from scripts.workbench import file_open_helper as helper
        root = self.root / 'folder-helper-root'
        folder = root / '融科' / '卫生间' / '原合同'
        folder.mkdir(parents=True)
        requests = self.root / 'helper-queue'
        requests.mkdir()
        import uuid
        token = uuid.uuid4().hex
        item = requests / (token + '.json')
        receipts = self.root / 'helper-results'
        item.write_text(json.dumps({'kind': 'directory', 'path': str(folder),
                                    'sha': None, 'created': time.time()}), encoding='utf8')
        with (patch.object(helper, 'ROOT', root), patch.object(helper, 'QUEUE', requests),
              patch.object(helper, 'RESULTS', receipts),
              patch.object(helper, 'LOG', self.root / 'helper.log'),
              patch.object(helper.os, 'startfile') as start):
            helper.process(item)
            start.assert_called_once_with(str(folder.resolve()))
        self.assertFalse(item.exists())
        receipt = json.loads((receipts / (token + '.json')).read_text(encoding='utf8'))
        self.assertEqual(receipt['status'], 'accepted')
        from backend.workbench.contract_search_views import wait_open_receipt
        with override_settings(WORKBENCH_ROOT=self.root):
            result_dir = self.root / 'desktop-opener' / 'results'
            result_dir.mkdir(parents=True)
            (result_dir / (token + '.json')).write_text(json.dumps(receipt), encoding='utf8')
            self.assertTrue(wait_open_receipt(token, max_wait=0.1))
            self.assertFalse((result_dir / (token + '.json')).exists())
            (result_dir / (token + '.json')).write_text(json.dumps(
                {'status': 'failed', 'detail': 'Unsupported file type or digest'}), encoding='utf8')
            with self.assertRaisesRegex(OSError, 'Unsupported file type or digest'):
                wait_open_receipt(token, max_wait=0.1)
            with self.assertRaisesRegex(OSError, '未返回打开结果'):
                wait_open_receipt(token, max_wait=0.15)

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.client.get('/contract-search/').status_code, 302)

    def test_text_inside_documents_is_found_only_in_granted_files(self):
        from backend.assistant import passages
        from tests.workbench.test_passages import write_docx
        directory = self.root / 'data-completion'
        directory.mkdir(exist_ok=True)
        records = []
        for name, clause in (('A座施工合同.docx', 'A座质保金为结算价的3%。'), ('B座施工合同.docx', 'B座质保金为结算价的5%。')):
            source = self.root / name
            write_docx(source, ['第一条 工程概况。', clause])
            records.append(dict(path=str(source), suffix='.docx', sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                                registry_present=True, technical_status='SUPPORTING_ATTACHMENT_REGISTERED_NOT_PRICE_APPROVED'))
        (directory / 'main-coverage.json').write_text(json.dumps(records, ensure_ascii=False), encoding='utf8')
        with override_settings(PASSAGE_INDEX_DIR=self.root / 'passage-index'):
            # Before the index exists the page is the plain name search.
            self.assertIsNone(self.client.get('/contract-search/', {'q': '质保金'}).context['content'])
            passages.build(ledger_rows(self.actor))
            response = self.client.get('/contract-search/', {'q': '质保金'})
            self.assertEqual(response.context['page'].paginator.count, 0)  # no file is named 质保金
            self.assertEqual(len(response.context['content']['hits']), 2)
            self.assertContains(response, '正文命中')
            self.assertContains(response, '结算价的5%')

            reader = get_user_model().objects.create_user('clause_reader')
            reader.user_permissions.add(*Permission.objects.filter(content_type__app_label='core', codename__in=[
                'view_nativeexcelpricecandidate', 'view_nativeexcelpartialpriceevidence', 'view_excelpriceintake', 'view_machinepriceintake']))
            asset = SourceAsset.objects.create(sha256=records[0]['sha256'], size_bytes=1, extension='.docx')
            occurrence = SourceOccurrence.objects.create(asset=asset, registry_namespace='clause-test', registry_id='a',
                                                         original_path=records[0]['path'])
            grant = SourceGrant.objects.create(user=reader, occurrence=occurrence)
            self.client.force_login(reader)
            response = self.client.get('/contract-search/', {'q': '质保金'})
            self.assertEqual([h['file_name'] for h in response.context['content']['hits']], ['A座施工合同.docx'])
            self.assertNotContains(response, '结算价的5%')
            grant.revoked_at = timezone.now()
            grant.save()
            self.assertEqual(self.client.get('/contract-search/', {'q': '质保金'}).context['content']['hits'], [])

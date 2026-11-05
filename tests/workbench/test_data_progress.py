import io
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from openpyxl import load_workbook
from tests.workbench import test_function_integration as fixture
from backend.workbench import navigation
from backend.core.models import NativeExcelPriceCandidate, ExcelIntegrationRun
from backend.suppliers.models import Supplier, SupplierAccess


@override_settings(WORKBENCH_MODE='registry')
class DataProgressTests(TestCase):
    setUp = fixture.FunctionIntegrationTests.setUp

    def test_navigation_tabs_legacy_and_indicators(self):
        for url in ('/business/data-completion/', '/business/data-completion/progress/', '/business/dashboard/'):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['nav_module']['key'], 'data')
            self.assertEqual([t['label'] for t in response.context['nav_tabs']], ['资料检索', '上传资料', '待处理', '资料台账', '数据进度', '台账导入'])
            self.assertEqual(sum(t['active'] for t in response.context['nav_tabs']), 1)
        self.assertEqual(navigation.active_module('/analytics/'), 'reference')
        self.assertEqual(len(navigation.MODULES), 7)
        self.assertNotIn('数据覆盖与进展', str(navigation.TABS['reference']))

    def test_live_counts_and_no_personal_quotes(self):
        response = self.client.get('/business/data-completion/progress/')
        stats = response.context['data_stats']
        self.assertEqual(stats['已登记Excel文件（路径数）'], 1)
        self.assertEqual(stats['已提取完整价格候选（行）'], 2)
        self.assertEqual(stats['技术校验通过（行）'] + stats['待处理技术异常（行）'], 2)
        self.assertNotContains(response, '我的报价草稿')
        self.assertNotContains(response, '我的费用完整报价')
        self.assertEqual(response.context['business_stats']['当前可用正式原生价格（行）'], 0)
        self.assertContains(response, '当前待处理事项')
        self.assertNotContains(response, 'name="business_confirmed"')
        self.assertEqual(NativeExcelPriceCandidate.objects.count(), 2)

    def test_ledger_filters_details_export_use_same_database_rows(self):
        ExcelIntegrationRun.objects.create(source=self.source, parser_version='QA', status='ERROR', findings={'error':'Synthetic parser issue'})
        response = self.client.get('/business/data-completion/?kind=excel')
        self.assertEqual(response.context['page'].paginator.count, 1)
        self.assertContains(response, '查看价格明细')
        self.assertContains(response, 'Synthetic parser issue')
        self.assertNotContains(response, '新增完整 / 缺字段记录')
        self.assertEqual(self.client.get('/business/data-completion/?q=nonexistent').context['page'].paginator.count, 0)
        exported = self.client.get('/business/data-completion/?kind=excel&export=xlsx')
        book = load_workbook(io.BytesIO(exported.content))
        self.assertEqual(book.active.max_row, 2)
        self.assertEqual(book.active['F2'].value, '2')

    def test_permissions_do_not_expand(self):
        user = get_user_model().objects.create_user('progress-reader')
        self.client.force_login(user)
        urls = ['/business/data-completion/', '/business/data-completion/progress/', '/business/dashboard/']
        for url in urls: self.assertEqual(self.client.get(url).status_code, 403)
        codes = ['view_nativeexcelpricecandidate', 'view_nativeexcelpartialpriceevidence', 'view_excelpriceintake', 'view_machinepriceintake']
        user.user_permissions.add(*Permission.objects.filter(content_type__app_label='core', codename__in=codes))
        response = self.client.get(urls[1])
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('已确认主合同（份）', response.context['business_stats'])
        self.assertNotContains(response, '合同及供应商确权</a>')
        supplier = Supplier.objects.create(supplier_code='SCOPE', name='Scoped supplier')
        SupplierAccess.objects.create(user=user, supplier=supplier)
        for url in urls: self.assertEqual(self.client.get(url).status_code, 403)
        self.client.logout()
        for url in urls: self.assertEqual(self.client.get(url).status_code, 302)

    def test_existing_coverage_dispositions_and_source_grants(self):
        import json
        from django.utils import timezone
        from backend.core.models import SourceAsset, SourceOccurrence, SourceGrant
        from backend.workbench.data_progress import ledger_rows
        directory = self.root / 'data-completion'
        directory.mkdir()
        records = []
        for i, suffix in enumerate(('.pdf', '.docx', '.dwg', '.zip', '.xlsx')):
            records.append(dict(path=str(self.root / ('original'+suffix)), sha256=str(i+1)*64,
                suffix=suffix, registry_present=True, technical_status='PRESERVED_STATUS',
                pending_classification='SUMMARY_OR_LUMP_SUM_NOT_UNIT_RATE', classification_reason='Original review disposition'))
        (directory/'main-coverage.json').write_text(json.dumps(records), encoding='utf8')
        rows = ledger_rows(self.actor)
        self.assertEqual(len(rows), 6)
        for record in records:
            row = next(r for r in rows if r['path'] == record['path'])
            for key in ('technical_status', 'pending_classification', 'classification_reason'):
                self.assertEqual(row[key], record[key])
        reader = get_user_model().objects.create_user('source-limited')
        self.assertEqual(ledger_rows(reader), [])
        asset = SourceAsset.objects.create(sha256=records[0]['sha256'], size_bytes=1, extension='.pdf')
        occurrence = SourceOccurrence.objects.create(asset=asset, registry_namespace='coverage-test', registry_id='one', original_path=records[0]['path'])
        grant = SourceGrant.objects.create(user=reader, occurrence=occurrence)
        self.assertEqual([r['path'] for r in ledger_rows(reader)], [records[0]['path']])
        grant.revoked_at = timezone.now(); grant.save()
        self.assertEqual(ledger_rows(reader), [])

    def test_path_aliases_merge_but_distinct_paths_are_preserved(self):
        import json
        from backend.workbench.data_progress import ledger_rows
        from backend.ingestion.source_paths import PROJECT_ROOT
        directory = self.root / 'data-completion'; directory.mkdir()
        path = self.source.original_root + '/' + self.source.relative_path
        record = dict(path=path, sha256=self.source.source_sha256, suffix='.xlsx', registry_present=True,
                      technical_status='REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW')
        other = {**record, 'path': str(self.root / 'different-path.xlsx')}
        (directory/'main-coverage.json').write_text(json.dumps([record, other]), encoding='utf8')
        self.assertEqual(len(ledger_rows(self.actor)), 2)

    def test_native_file_open_is_authorized_local_verified_and_post_only(self):
        import hashlib
        from unittest.mock import patch
        from django.utils import timezone
        from backend.core.models import SourceAsset, SourceOccurrence, SourceGrant
        from backend.workbench.data_progress import ledger_rows

        document = self.root / 'read-me.pdf'
        document.write_bytes(b'%PDF-1.4\nunit-test')
        sha = hashlib.sha256(document.read_bytes()).hexdigest()
        folder = self.root / 'data-completion'
        folder.mkdir(exist_ok=True)
        (folder / 'main-coverage.json').write_text(
            __import__('json').dumps([dict(
                path=str(document), sha256=sha, suffix='.pdf', registry_present=True,
                technical_status='PDF_EXISTING_EVIDENCE_OR_UNEXTRACTED_NO_NEW_OCR')]), encoding='utf8')
        entry = next(r for r in ledger_rows(self.actor) if r['display_path'] == str(document))
        url = '/business/data-completion/open/' + entry['file_key'] + '/'
        self.assertContains(self.client.get('/business/data-completion/'), '本机打开')
        self.assertEqual(self.client.get(url).status_code, 405)
        with patch('backend.workbench.data_completion_views.native_open') as launcher:
            result = self.client.post(url, {'return_to': '/business/data-completion/?kind=pdf'}, HTTP_HOST='127.0.0.1:8899')
            self.assertEqual(result.status_code, 302)
            self.assertEqual(result.url, '/business/data-completion/?kind=pdf')
            launcher.assert_called_once()
            self.assertEqual(str(launcher.call_args.args[0]), str(document.resolve()))
        # Content is no longer identical to the registered hash.
        document.write_bytes(b'changed')
        with patch('backend.workbench.data_completion_views.native_open') as launcher:
            self.assertEqual(self.client.post(url, HTTP_HOST='127.0.0.1:8899').status_code, 302)
            launcher.assert_not_called()
        with patch('backend.workbench.data_completion_views.native_open') as launcher:
            self.assertEqual(self.client.post(url, REMOTE_ADDR='192.168.0.10', HTTP_HOST='127.0.0.1:8899').status_code, 403)
            launcher.assert_not_called()

        reader = get_user_model().objects.create_user('file-open-reader')
        perms = ['view_nativeexcelpricecandidate', 'view_nativeexcelpartialpriceevidence',
                 'view_excelpriceintake', 'view_machinepriceintake']
        reader.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='core', codename__in=perms))
        asset = SourceAsset.objects.create(sha256=sha, size_bytes=1, extension='.pdf')
        occurrence = SourceOccurrence.objects.create(asset=asset, registry_namespace='file-open-test',
            registry_id='record-one', original_path=str(document))
        grant = SourceGrant.objects.create(user=reader, occurrence=occurrence)
        self.client.force_login(reader)
        with patch('backend.workbench.data_completion_views.native_open') as launcher:
            self.assertEqual(self.client.post(url, HTTP_HOST='127.0.0.1:8899').status_code, 302)
            launcher.assert_not_called()  # still hash-mismatched
        grant.revoked_at = timezone.now()
        grant.save()
        with patch('backend.workbench.data_completion_views.native_open') as launcher:
            self.assertEqual(self.client.post(url, HTTP_HOST='127.0.0.1:8899').status_code, 404)
            launcher.assert_not_called()

    def test_file_open_handoff_requires_desktop_helper(self):
        import hashlib
        import json
        import time
        from pathlib import Path
        from backend.workbench.data_completion_views import native_open

        folder = self.root / 'desktop-opener'
        folder.mkdir()
        document = self.root / 'sample.pdf'
        document.write_bytes(b'valid-pdf-placeholder')
        digest = hashlib.sha256(document.read_bytes()).hexdigest()
        with self.assertRaises(OSError):
            native_open(document, digest)

        (folder / 'heartbeat.json').write_text(json.dumps({'session': 0, 'time': time.time()}), encoding='utf8')
        with self.assertRaises(OSError):
            native_open(document, digest)
        (folder / 'heartbeat.json').write_text(json.dumps({'session': 1, 'time': time.time() - 100}), encoding='utf8')
        with self.assertRaises(OSError):
            native_open(document, digest)
        (folder / 'heartbeat.json').write_text(json.dumps({'session': 1, 'time': time.time()}), encoding='utf8')
        with self.assertRaisesRegex(OSError, '旧版本'):
            native_open(document, digest)
        (folder / 'heartbeat.json').write_text(json.dumps({'session': 1, 'time': time.time(), 'protocol': 2}), encoding='utf8')
        token = native_open(document, digest)
        self.assertEqual(len(token), 32)
        requests = list((folder / 'requests').glob('*.json'))
        self.assertEqual(len(requests), 1)
        event = json.loads(requests[0].read_text(encoding='utf8'))
        self.assertEqual(event['path'], str(document))
        self.assertEqual(event['sha'], digest)

    def test_legacy_path_is_hidden_from_ledger_and_export(self):
        import json
        from backend.ingestion.source_paths import SOURCE_HOME
        old = 'D:\\程序\\database\\融科\\source-contract.pdf'
        folder = self.root / 'data-completion'
        folder.mkdir(exist_ok=True)
        (folder / 'main-coverage.json').write_text(json.dumps([dict(
            path=old, sha256='f' * 64, suffix='.pdf', registry_present=True,
            technical_status='CONTRACT_SOURCE_IDENTITY_PENDING')]), encoding='utf8')
        response = self.client.get('/business/data-completion/?kind=pdf')
        self.assertContains(response, str(SOURCE_HOME))
        self.assertNotContains(response, old)
        workbook = load_workbook(io.BytesIO(
            self.client.get('/business/data-completion/?kind=pdf&export=xlsx').content))
        self.assertIn(str(SOURCE_HOME), workbook.active['A2'].value)
        self.assertNotIn(old, workbook.active['A2'].value)

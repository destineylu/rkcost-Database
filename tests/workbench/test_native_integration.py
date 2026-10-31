import io
import tempfile
from pathlib import Path
from types import SimpleNamespace
from django.test import TestCase, override_settings, Client
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from backend.core.models import NativeExcelSource, NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence, PricePublication
from backend.ingestion.native_excel_integration import parse_workbook, ingest_source, sha_file, headers
from backend.ingestion.unified_prices import unified_queryset
from backend.workbench.unified_price_views import workbook_bytes
from openpyxl import Workbook, load_workbook


def excel_bytes(rows, sheet='清单'):
    wb = Workbook(); ws = wb.active; ws.title = sheet
    for row in rows: ws.append(row)
    data = io.BytesIO(); wb.save(data); return data.getvalue()


class NativeIntegrationTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.settings_override = override_settings(WORKBENCH_ROOT=self.root)
        self.settings_override.enable(); self.addCleanup(self.settings_override.disable)
        self.actor = get_user_model().objects.create_superuser('integration-fixture', password='fixture-only-12345')
        self.client.login(username=self.actor.username, password='fixture-only-12345')

    def source(self, data, key='a'):
        path = self.root / (key + '.xlsx'); path.write_bytes(data)
        return NativeExcelSource.objects.create(source_key=key * 64, relative_path=path.name, original_root=str(self.root),
            source_sha256=sha_file(path), size_bytes=len(data), document_stage_candidate='CONTRACT_ATTACHMENT',
            project_group_candidate='合成项目', business_directory='合成', building_hint='A座', parser_version='FIXTURE',
            parsing_state='REGISTERED', findings={'synthetic': True})

    def test_split_header_and_singleton_keep_coordinates(self):
        data = excel_bytes([['序号', '项目名称', '计量单位', '工程量', '金额（元）'],
            [None, None, None, None, '综合单价', '合价'], [1, '风机', '台', 2, 123, 246]])
        source = self.source(data)
        full, partial, sheets = parse_workbook(self.root / source.relative_path, source)
        self.assertEqual(len(full), 1); self.assertEqual(full[0]['source_row'], 3)
        self.assertEqual(full[0]['source_columns']['rate'], 5); self.assertEqual(partial, [])

    def test_multi_vendor_and_tax_prices_preserved_separately(self):
        data = excel_bytes([['项目名称', '单位', '数量', '含税单价', '不含税单价'], ['玻璃', '㎡', 1, 113, 100]])
        source = self.source(data); run = ingest_source(source)
        self.assertNotEqual(run.status, 'ERROR', run.findings)
        self.assertEqual(source.price_rows.count(), 0); self.assertEqual(source.partial_price_rows.count(), 2)
        self.assertEqual(set(source.partial_price_rows.values_list('unit_price_raw', flat=True)), {'113', '100'})
        detail = self.client.get(f'/price-candidates/native-excel/partial/{source.partial_price_rows.first().pk}/')
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, '这是明确标注的往期参考价')
        self.assertEqual(self.client.get('/price-candidates/native-excel/quality/').status_code, 200)
        ingest_source(source, retry=True)
        self.assertEqual(source.partial_price_rows.count(), 2)

    def test_idempotence_resume_and_source_change(self):
        source = self.source(excel_bytes([['名称', '单位', '数量', '单价', '合价'], ['泵', '台', 2, 3, 6]]))
        run = ingest_source(source); self.assertEqual(run.complete_rows, 1, run.findings)
        ingest_source(source); ingest_source(source, retry=True)
        self.assertEqual(source.price_rows.count(), 1)
        self.assertEqual(PricePublication.objects.count(), 0)
        (self.root / source.relative_path).write_bytes(b'changed')
        self.assertEqual(ingest_source(source, retry=True).status, 'ERROR')
        self.assertEqual(source.price_rows.count(), 1)

    def test_summary_and_cost_analysis_never_main_prices(self):
        data = excel_bytes([['名称', '单位', '数量', '单价', '合价'], ['人工费', '工日', 2, 30, 60]], '综合单价分析')
        s = self.source(data); self.assertEqual(parse_workbook(self.root / s.relative_path, s)[0], [])
        data = excel_bytes([['名称', '单位', '数量', '单价', '合价'], ['小计', '项', 1, 20, 20]])
        s = self.source(data, 'b'); self.assertEqual(parse_workbook(self.root / s.relative_path, s)[0], [])

    def test_login_permissions_upload_duplicate_and_context_separation(self):
        url = '/prices/unified/upload/'
        self.client.logout(); self.assertEqual(self.client.get(url).status_code, 302)
        user = get_user_model().objects.create_user('no-import', password='fixture-only-12345')
        self.client.force_login(user); self.assertEqual(self.client.get(url).status_code, 403)
        self.client.login(username=self.actor.username, password='fixture-only-12345')
        data = excel_bytes([['名称', '单位', '数量', '单价', '合价'], ['设备', '台', 2, 12, 24]])
        def upload(supplier):
            return self.client.post(url, {'files': SimpleUploadedFile('quote.xlsx', data), 'project': '合成项目',
                'supplier': supplier, 'stage': 'QUOTATION'})
        self.assertEqual(upload('甲').status_code, 200); self.assertEqual(upload('甲').status_code, 200)
        self.assertEqual(NativeExcelSource.objects.count(), 1); self.assertEqual(NativeExcelPriceCandidate.objects.count(), 1)
        self.assertEqual(upload('乙').status_code, 200)
        self.assertEqual(NativeExcelSource.objects.count(), 2); self.assertEqual(NativeExcelPriceCandidate.objects.count(), 2)
        self.assertEqual(PricePublication.objects.count(), 0)
        self.assertEqual(self.client.get('/prices/unified/').status_code, 200)
        self.assertEqual(unified_queryset({'kind': 'NATIVE'}).count(), 2)
        self.assertEqual(unified_queryset({'kind': 'NATIVE', 'supplier': '甲'}).count(), 1)
        self.assertEqual(self.client.get('/prices/unified/?export=xlsx').status_code, 200)

    def test_export_raw_text_never_executes_as_formula(self):
        data = workbook_bytes([['=HYPERLINK("https://example.invalid")', '+SUM(1,2)', '原文\x02标记']], ['来源', '名称', '原始控制字符'])
        wb = load_workbook(io.BytesIO(data), data_only=False)
        self.assertEqual(wb.active['A2'].data_type, 's'); self.assertEqual(wb.active['B2'].data_type, 's')
        self.assertEqual(wb.active['C2'].value, '原文\\u0002标记')

    def test_missing_unit_and_unvalidated_product_remain_independent_evidence(self):
        source = self.source(excel_bytes([['名称', '数量', '单价', '合价'], ['维修', '3台', 1300, 3900]]))
        run = ingest_source(source)
        self.assertNotEqual(run.status, 'ERROR', run.findings)
        self.assertEqual(source.price_rows.count(), 0)
        row = source.partial_price_rows.get(); self.assertEqual(row.unit_raw, ''); self.assertEqual(row.quantity_raw, '3台')
        source = self.source(excel_bytes([['名称', '单位', '数量', '单价', '合价'], ['井检查', '个', 3, 70, 2520]]), 'b')
        run = ingest_source(source)
        self.assertNotEqual(run.status, 'ERROR', run.findings)
        self.assertEqual(source.price_rows.count(), 0)
        self.assertEqual(source.partial_price_rows.get().unit_raw, '个')

    def test_csrf_rejects_untrusted_upload(self):
        client = Client(enforce_csrf_checks=True); client.force_login(self.actor)
        self.assertEqual(client.post('/prices/unified/upload/', {}).status_code, 403)

    @override_settings(WORKBENCH_MODE='registry')
    def test_pdf_source_grants_are_not_bypassed_by_unified_search(self):
        from backend.core.models import SourceAsset, SourceOccurrence, Evidence, MachinePriceIntake
        from backend.core.validation import canonical_digest
        from django.contrib.auth.models import Permission
        asset = SourceAsset.objects.create(sha256='f' * 64, size_bytes=10, extension='.pdf')
        occurrence = SourceOccurrence.objects.create(asset=asset, registry_namespace='pdf-price-corpus-source-v1',
            registry_id='SYNTHETIC-PDF', original_path='synthetic-private.pdf')
        observation = {'synthetic': True}
        evidence = Evidence.objects.create(occurrence=occurrence, key='synthetic-machine', locator_raw='page 1',
            locator={'kind': 'pdf', 'page': 1}, extraction_method='synthetic',
            extraction_version='PDF-MACHINE-ROW-PROPOSAL-v1', raw_observation=observation)
        pdf = MachinePriceIntake.objects.create(occurrence=occurrence, evidence=evidence, source_kind='draft',
            source_record_id='synthetic-row', source_id='SYNTHETIC-PDF', source_sha256=asset.sha256, page=1,
            item_name='PRIVATE-PDF-ITEM', unit_raw='台', quantity_raw='1', unit_price_raw='100', amount_raw='100',
            preliminary_preflight='REVIEW', group_key='SYNTHETIC', evidence_snapshot_sha256=canonical_digest(observation))
        actor = get_user_model().objects.create_user('no-pdf-grants', password='fixture-only-12345')
        actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core', codename__in=[
            'view_nativeexcelpricecandidate', 'view_nativeexcelpartialpriceevidence', 'view_excelpriceintake', 'view_machinepriceintake']))
        self.client.force_login(actor)
        response = self.client.get('/prices/unified/?kind=PDF')
        self.assertEqual(response.status_code, 200); self.assertNotContains(response, 'PRIVATE-PDF-ITEM')
        self.assertEqual(self.client.get(f'/prices/unified/PDF/{pdf.pk}/').status_code, 404)

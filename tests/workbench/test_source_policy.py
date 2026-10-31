"""Native Excel is the primary price basis; unapproved PDF candidates stay traceable only."""
import uuid
from pathlib import Path
from unittest.mock import patch
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase, override_settings
from backend.core.models import SourceAsset, SourceOccurrence, Evidence, MachinePriceIntake
from backend.core.validation import canonical_digest
from backend.ingestion.source_paths import local_original, SOURCE_HOME
from backend.ingestion.storage import IngestionError
from backend.ingestion.unified_prices import unified_queryset
from backend.quotation import services as quotes
from tests.workbench import test_function_integration as fixture


def make_pdf_candidate():
    asset = SourceAsset.objects.create(sha256='e' * 64, size_bytes=1, extension='.pdf')
    occurrence = SourceOccurrence.objects.create(asset=asset, registry_namespace='simulation',
        registry_id='simulation-pdf-policy', original_path='synthetic.pdf')
    proof = Evidence.objects.create(occurrence=occurrence, key='synthetic-pdf-policy', locator={'kind': 'pdf', 'page': 1},
        locator_raw='1', extraction_method='simulation', extraction_version='PDF-MACHINE-ROW-PROPOSAL-v1', raw_observation={})
    return MachinePriceIntake.objects.create(occurrence=occurrence, evidence=proof, source_kind='draft',
        source_record_id='simulation-pdf-policy', source_id='SIM', source_sha256=asset.sha256, page=1,
        item_name='合成风机识别行', unit_raw='台', quantity_raw='1', unit_price_raw='100', amount_raw='100',
        preliminary_preflight='HOLD', group_key='SIM', evidence_snapshot_sha256=canonical_digest({}))


@override_settings(WORKBENCH_MODE='registry')
class SourcePolicyTests(TestCase):
    setUp = fixture.FunctionIntegrationTests.setUp

    def test_pdf_candidates_leave_daily_search_but_remain_queryable(self):
        pdf = make_pdf_candidate()
        daily = list(unified_queryset({'q': '风机'}))
        self.assertTrue(daily)
        self.assertNotIn('PDF', {r['kind'] for r in daily})
        self.assertEqual(unified_queryset({'kind': 'PDF'}).count(), 1)
        self.assertIn(str(pdf.pk).replace('-', ''), {str(r['item_id']).replace('-', '') for r in unified_queryset({'q': '风机', 'include_pdf': '1'}) if r['kind'] == 'PDF'})
        self.assertEqual(MachinePriceIntake.objects.count(), 1)

    def test_native_rows_rank_by_batch_tier(self):
        rows = list(unified_queryset({}))
        self.assertEqual([r['tier'] for r in rows], sorted(r['tier'] for r in rows))
        self.assertTrue({r['tier'] for r in rows} <= {1, 2})

    def test_pdf_candidate_cannot_enter_a_quote(self):
        make_pdf_candidate()
        record = unified_queryset({'kind': 'PDF'}).first()
        with self.assertRaisesMessage(IngestionError, '历史PDF识别候选仅供原件追溯'):
            quotes.reference_candidates(self.actor, self.quote.pk, 1, [record], str(uuid.uuid4()), True)
        self.assertEqual(self.quote.lines.count(), 0)

    def test_analysis_pool_excludes_pdf(self):
        from backend.analysis import services
        make_pdf_candidate()
        rows = services.pool(self.actor, {}, allowed_pdf=None)
        self.assertNotIn('PDF', {r['kind'] for r in rows})
        self.assertTrue(all('tier' not in services.source_identity(r) for r in rows))


class SourcePathTests(SimpleTestCase):
    def test_legacy_tree_maps_to_project_copy(self):
        old = r'D:\程序\database\融科\融科2025-2026合同成本\A座\清单.xlsx'
        self.assertEqual(local_original(old), SOURCE_HOME / '融科2025-2026合同成本' / 'A座' / '清单.xlsx')
        self.assertEqual(local_original('d:/程序/DATABASE/融科/融科/x.pdf'), SOURCE_HOME / '融科' / 'x.pdf')
        self.assertEqual(local_original(r'C:\other\x.xlsx'), Path(r'C:\other\x.xlsx'))

    @override_settings(PDF_OCR_DISABLED=True)
    def test_ocr_refused_in_workbench_runtime(self):
        from backend.ingestion.ocr_adapter import WindowsOCR
        engine = WindowsOCR.__new__(WindowsOCR)
        with self.assertRaisesMessage(IngestionError, 'pdf_ocr_disabled'):
            engine.recognize([{'id': 'x', 'image': 'y'}])


@override_settings(WORKBENCH_MODE='registry')
class SourcePreviewTests(TestCase):
    setUp = fixture.FunctionIntegrationTests.setUp

    def write_source(self):
        import hashlib
        from openpyxl import Workbook
        book = Workbook(); sheet = book.active; sheet.title = '清单'
        sheet.append(['序号', '名称', '单位', '数量', '单价', '合价'])
        sheet.append([1, '合成风机', 'm2', 2, 12.34, 24.68])
        sheet.append([2, '合成阀门', '台', 2, 100, 200])
        path = self.root / self.source.relative_path
        book.save(path)
        # Snapshots are immutable through the model; the fixture sets the hash directly.
        type(self.source).objects.filter(pk=self.source.pk).update(source_sha256=hashlib.sha256(path.read_bytes()).hexdigest())

    def test_preview_highlights_cited_row_and_rejects_changed_file(self):
        from backend.ingestion import source_paths
        with patch.object(source_paths, 'SOURCE_HOME', self.root), patch('backend.workbench.source_preview_views.SOURCE_HOME', self.root), \
                patch('backend.workbench.source_preview_views.PROJECT_ROOT', self.root):
            self.write_source()
            url = f'/prices/unified/NATIVE/{self.rows[0].pk}/sheet/'
            response = self.client.get(url)
            self.assertContains(response, 'class="target-row"><th class="num">2</th>')
            self.assertContains(response, '合成风机')
            self.assertEqual(self.client.get(f'/prices/unified/NATIVE/{self.rows[0].pk}/original/').status_code, 200)
            type(self.source).objects.filter(pk=self.source.pk).update(source_sha256='f' * 64)
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.get(f'/prices/unified/PDF/{self.rows[0].pk}/sheet/').status_code, 404)

    def test_preview_requires_price_permission(self):
        from django.contrib.auth.models import User
        reader = User.objects.create_user('preview-reader', password='fixture-only')
        self.client.force_login(reader)
        self.assertEqual(self.client.get(f'/prices/unified/NATIVE/{self.rows[0].pk}/sheet/').status_code, 403)


@override_settings(WORKBENCH_MODE='registry')
class SearchEquivalenceTests(TestCase):
    setUp = fixture.FunctionIntegrationTests.setUp

    def test_area_unit_spellings_find_the_same_rows(self):
        self.assertEqual(unified_queryset({'unit': 'm2'}).count(), 1)
        for spelling in ('M2', '㎡', 'm²', '平米'):
            self.assertEqual(unified_queryset({'unit': spelling}).count(), 1, spelling)
        self.assertEqual(unified_queryset({'unit': '台'}).count(), 1)

    def test_repair_words_are_equivalent_but_other_words_are_not(self):
        from backend.core.models import NativeExcelPriceCandidate
        row = self.rows[0]
        NativeExcelPriceCandidate.objects.filter(pk=row.pk).update(item_name='墙面修补')
        for word in ('修复', '修补', '恢复'):
            self.assertEqual(unified_queryset({'q': '墙面 ' + word}).count(), 1, word)
        self.assertEqual(unified_queryset({'q': '墙面 拆除'}).count(), 0)


class BoqHeadingTests(SimpleTestCase):
    def build(self, rows):
        import tempfile
        from openpyxl import Workbook
        book = Workbook(); sheet = book.active; sheet.title = '报价'
        sheet.append(['序号', '列项内容', '数量', '单位', '单价/元', '总价/元'])
        for row in rows:
            sheet.append(row)
        path = Path(tempfile.mkdtemp()) / 'boq.xlsx'
        book.save(path)
        return path

    def test_category_headings_are_skipped_and_reported(self):
        from backend.quotation.boq import rows_from_boq
        path = self.build([['', '拆除工程', None, None, None, None], [1, '拆除顶棚', 95.32, 'm2', None, None],
                           ['', '整个项目', None, None, None, 6103.7], [2, '拆除隔墙', 20, 'm2', None, None]])
        skipped = []
        rows, issues = rows_from_boq(path, skipped)
        self.assertEqual([r['name'] for r in rows], ['拆除顶棚', '拆除隔墙'])
        # "整个项目" is a summary row the importer already filters; only true headings are counted here.
        self.assertEqual([name for _, _, name in skipped], ['拆除工程'])
        self.assertEqual(issues, [])

    def test_item_with_quantity_but_no_unit_still_blocks(self):
        from backend.quotation.boq import rows_from_boq
        rows, issues = rows_from_boq(self.build([[1, '拆除顶棚', 95.32, None, None, None]]))
        self.assertEqual(rows, [])
        self.assertTrue(issues and '缺单位' in issues[0])


class BoqDisciplineTests(SimpleTestCase):
    def test_imported_lines_get_a_default_discipline_from_their_name(self):
        from backend.quotation.boq import discipline_from_name as d
        self.assertEqual(d('拆除顶棚（二层）'), 'demolition')
        self.assertEqual(d('强弱电管线设备拆除'), 'demolition')
        self.assertEqual(d('风机盘管安装'), 'hvac')
        self.assertEqual(d('石膏板吊顶安装'), 'decoration')
        self.assertEqual(d('桌椅'), 'other')


class BoqDescriptionTests(SimpleTestCase):
    def build(self, header, rows):
        import tempfile
        from openpyxl import Workbook
        book = Workbook(); sheet = book.active; sheet.title = '报价'
        sheet.append(header)
        for row in rows:
            sheet.append(row)
        path = Path(tempfile.mkdtemp()) / 'boq.xlsx'
        book.save(path)
        return path

    def test_all_descriptive_columns_are_kept_and_quantity_choice_is_reported(self):
        from backend.quotation.boq import rows_from_boq
        header = ['序号', '列项内容', '品牌', '规格型号', '数量', '复核工程量', '单位', '单价/元', '总价/元', '费用构成说明/做法说明']
        path = self.build(header, [[1, '拆除地面', None, '300厚', 95.32, 93.05, 'm2', None, None, '含积水清扫'],
                                   [2, '拆除隔墙', None, None, 20, 20, 'm2', None, None, '24厚陶粒砖墙']])
        notes = []
        rows, issues = rows_from_boq(path, [], notes)
        self.assertEqual(issues, [])
        self.assertEqual(rows[0]['specification'], '规格型号：300厚；做法说明：含积水清扫')
        self.assertEqual(rows[1]['specification'], '24厚陶粒砖墙')
        self.assertEqual(rows[0]['quantity'], '95.32')
        self.assertEqual(len(notes), 1)
        self.assertIn('复核工程量', notes[0])


class EvidenceLabelTests(SimpleTestCase):
    def test_partial_evidence_codes_are_plain_chinese(self):
        from backend.workbench.templatetags import ui_labels as u
        self.assertEqual(u.amount_check_label('UNVALIDATED_NUMERIC_SEGMENT'), '数量、单价、合价关系未验证')
        self.assertEqual(u.evidence_kind_label('MULTI_CONTEXT_RATE_COL_7'), '多口径单价（原表第7列）')
        self.assertEqual(u.stage_label('CONTRACT_ATTACHMENT'), '合同附件')
        self.assertEqual(u.columns_text({'name': 2, 'unit': 5, 'qty': None, 'rule_version': 'x'}), '名称第3列 · 单位第6列')

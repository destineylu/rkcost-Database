import hashlib
import io
import json
from pathlib import Path
import tempfile
import uuid
import zipfile
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.test import TestCase, SimpleTestCase
from backend.core.models import Evidence, ExtractionSnapshot, SourceOccurrence, AuditEvent
from backend.ingestion.registry import import_batch
from backend.ingestion.parsers.service import parse_stream, parse_occurrence
from backend.ingestion.parsers.package import Package
from backend.ingestion.storage import LocalStorage, IngestionError

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'parser'
S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'


def zip_bytes(parts):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, text in parts.items(): archive.writestr(name, text)
    return stream.getvalue()


def book_parts():
    return {'[Content_Types].xml': '<Types/>',
        'xl/workbook.xml': f'<workbook xmlns="{S}" xmlns:r="{R}"><workbookPr date1904="1"/><sheets><sheet name="金额" r:id="s1"/><sheet name="隐藏" state="hidden" r:id="s2"/><sheet name="深隐藏" state="veryHidden" r:id="s3"/></sheets><calcPr calcMode="manual"/></workbook>',
        'xl/_rels/workbook.xml.rels': f'<Relationships xmlns="{REL}">' + ''.join(f'<Relationship Id="s{i}" Type="{R}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in [1,2,3]) + f'<Relationship Id="st" Type="{R}/styles" Target="styles.xml"/><Relationship Id="str" Type="{R}/sharedStrings" Target="sharedStrings.xml"/></Relationships>',
        'xl/styles.xml': f'<styleSheet xmlns="{S}"><numFmts><numFmt numFmtId="164" formatCode="0.0000"/><numFmt numFmtId="165" formatCode="yyyy-mm-dd"/></numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="164"/><xf numFmtId="165"/></cellXfs></styleSheet>',
        'xl/sharedStrings.xml': f'<sst xmlns="{S}"><si><r><t>原始</t></r><r><t>文本</t></r><rPh><t>不重复注音</t></rPh></si></sst>',
        'xl/worksheets/sheet1.xml': (FIXTURES / 'workbook-sheet.xml').read_bytes(),
        'xl/worksheets/sheet2.xml': f'<worksheet xmlns="{S}"><sheetData/></worksheet>',
        'xl/worksheets/sheet3.xml': f'<worksheet xmlns="{S}"><sheetData/></worksheet>'}


class NativeParserTests(SimpleTestCase):
    def parse(self, changes=None):
        return parse_stream(io.BytesIO(zip_bytes({**book_parts(), **(changes or {})})), '.xlsx')

    def test_hidden_sheets_rows_columns_and_merged_metadata_preserved(self):
        result = self.parse()
        self.assertEqual([s['state'] for s in result['sheets']], ['visible','hidden','veryHidden'])
        sheet = result['sheets'][0]
        self.assertEqual(sheet['merged_ranges'], ['A1:C1'])
        self.assertNotIn('B1', sheet['rows'][0]['cells'])  # Never spread merged values.
        self.assertEqual(sheet['rows'][1]['attributes_raw']['hidden'], '1')
        self.assertEqual(sheet['columns_raw'][0]['hidden'], '1')
        self.assertEqual(sheet['sheet_format_raw']['zeroHeight'], '1')

    def test_missing_cache_empty_string_and_zero_distinguished(self):
        cells = self.parse()['sheets'][0]['rows'][1]['cells']
        self.assertEqual(cells['A2']['value'], '0')
        self.assertIsNone(cells['B2']['value'])
        self.assertEqual((cells['C2']['value'],cells['C2']['cache_state']), ('','empty_string'))
        self.assertEqual((cells['D2']['value'],cells['D2']['cache_state']), (None,'missing'))
        self.assertEqual((cells['E2']['value'],cells['E2']['cache_state']), ('0','present'))
        self.assertEqual(cells['E2']['cache_freshness'], 'not_recalculated')

    def test_exact_numeric_token_format_date_system_negative_and_error(self):
        result = self.parse(); rows = result['sheets'][0]['rows']
        self.assertEqual(rows[2]['cells']['A3']['value'], '123456789012345678.1234567890')
        self.assertEqual(rows[2]['cells']['A3']['number_format'], '0.0000')
        self.assertEqual(rows[2]['cells']['B3']['value'], '61')
        self.assertEqual(result['date_system'], '1904')
        self.assertEqual(rows[2]['cells']['C3']['kind'], 'error')
        self.assertEqual(rows[4]['cells']['B5']['value'], '-0.0001')
        self.assertFalse(result['formulas_recalculated'])

    def test_shared_formula_follower_keeps_master_not_invented_formula(self):
        cell = self.parse()['sheets'][0]['rows'][3]['cells']['B4']
        self.assertIsNone(cell['formula']['text_raw'])
        self.assertEqual(cell['formula']['shared_master']['coordinate'], 'A4')
        self.assertEqual(cell['formula']['shared_master']['text_raw'], 'A2+1')
        self.assertEqual(cell['formula']['attributes_raw']['si'], '2')

    def test_header_and_subtotal_are_hints_not_price_rows(self):
        rows = self.parse()['sheets'][0]['rows']
        self.assertEqual(rows[1]['preceding_header_candidate_rows'], [0])
        self.assertEqual(rows[4]['role_candidate']['kind'], 'subtotal_candidate')
        self.assertFalse(rows[4]['role_candidate']['business_confirmed'])

    def test_shared_text_has_no_phonetic_duplication(self):
        self.assertEqual(self.parse()['sheets'][0]['rows'][2]['cells']['D3']['value'], '原始文本')

    def test_external_relationship_is_rejected_without_fetch(self):
        parts = book_parts()
        parts['xl/_rels/workbook.xml.rels'] = f'<Relationships xmlns="{REL}"><Relationship Id="s1" Type="{R}/worksheet" Target="https://example.invalid/file" TargetMode="External"/></Relationships>'
        result = parse_stream(io.BytesIO(zip_bytes(parts)), '.xlsx')
        self.assertEqual(result['state'], 'failed'); self.assertEqual(result['warnings'], ['external_part_not_followed'])

    def test_unsafe_xml_declaration_and_malformed_xml_are_failed(self):
        result = self.parse({'xl/worksheets/sheet1.xml': '<!DOCTYPE x [<!ENTITY e "bad">]><x/>'})
        self.assertEqual(result['warnings'], ['unsafe_xml_declaration'])
        self.assertEqual(self.parse({'xl/worksheets/sheet1.xml': '<broken>'})['state'], 'failed')

    def test_duplicate_coordinates_negative_style_and_bad_shared_string_refused(self):
        for xml in [f'<c r="A1"><v>1</v></c><c r="A1"><v>2</v></c>',
                    '<c r="A1" s="-1"><v>1</v></c>', '<c r="A1" t="s"><v>-1</v></c>']:
            result = self.parse({'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{S}"><sheetData><row r="1">{xml}</row></sheetData></worksheet>'})
            self.assertEqual(result['state'], 'failed')

    def test_duplicate_parts_refused(self):
        stream = io.BytesIO()
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            with zipfile.ZipFile(stream,'w') as z:
                z.writestr('xl/workbook.xml','one'); z.writestr('xl/workbook.xml','two')
        result = parse_stream(io.BytesIO(stream.getvalue()), '.xlsx')
        self.assertEqual(result['warnings'], ['duplicate_package_part'])

    def test_docx_paragraph_table_merge_control_and_order(self):
        result = parse_stream(io.BytesIO(zip_bytes({'word/document.xml': (FIXTURES/'docx-body.xml').read_bytes()})), '.docx')
        body = result['body']
        self.assertEqual(body[0]['text'], '甲\t乙\n丙链接')
        self.assertEqual(body[1]['rows'][0]['cells'][0]['grid_span'], 2)
        self.assertEqual(body[1]['rows'][1]['cells'][0]['vertical_merge'], 'continue')
        self.assertEqual(body[1]['rows'][1]['cells'][0]['blocks'][-1]['text'], '')
        self.assertEqual(body[2]['kind'], 'structure_marker')
        self.assertEqual(body[3]['blocks'][0]['text'], '保留控件正文')
        self.assertEqual(body[0]['locator'], {'kind':'body','block':'word/document.xml#B1'})
        self.assertFalse(result['page_numbers_inferred'])

    def test_docx_tracked_changes_and_field_codes_not_silently_evaluated(self):
        result = parse_stream(io.BytesIO(zip_bytes({'word/document.xml': (FIXTURES/'docx-body.xml').read_bytes()})), '.docx')
        paragraph = result['body'][4]
        self.assertEqual(paragraph['text'], '新价待审字段保存值')
        self.assertEqual(paragraph['deleted_text_raw'], ['旧价'])
        self.assertEqual(paragraph['field_instructions_raw'], [' DOCPROPERTY amount '])
        self.assertEqual(result['state'], 'partial'); self.assertFalse(result['fields_evaluated'])

    def test_legacy_word_and_pdf_are_explicitly_unsupported(self):
        self.assertEqual(parse_stream(io.BytesIO(b''), '.doc')['warnings'], ['legacy_word_requires_controlled_conversion'])
        self.assertEqual(parse_stream(io.BytesIO(b''), '.pdf')['state'], 'unsupported')

    def test_macros_never_executed(self):
        result = self.parse({'xl/vbaProject.bin': b'fixture bytes only'})
        self.assertFalse(result['macros_executed'])
        self.assertIn('macros_preserved_not_executed',result['warnings'])

    def test_docx_tab_stop_properties_are_not_body_characters(self):
        xml='<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="1440"/></w:tabs></w:pPr><w:r><w:t>正文</w:t><w:tab/><w:t>真实制表符</w:t></w:r></w:p></w:body></w:document>'
        data=parse_stream(io.BytesIO(zip_bytes({'word/document.xml':xml})),'.docx')
        self.assertEqual(data['body'][0]['text'],'正文\t真实制表符')


class ParsingServiceTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.storage = LocalStorage(self.root/'controlled')
        self.source = self.root/'originals';self.source.mkdir()
        self.actor = User.objects.create_user(username='fixture-parser')
        self.actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core', codename__in=['add_sourceasset','add_extractionsnapshot']))
        content = zip_bytes(book_parts()); (self.source/'source.xlsx').write_bytes(content)
        record = {'id':'fixture','path':'source.xlsx','sha256':hashlib.sha256(content).hexdigest(),'bytes':len(content),'extension':'.xlsx'}
        import_batch(records=[record],namespace='fixture',idempotency_key=uuid.uuid4(),actor=self.actor,source_root=self.source,storage=self.storage)
        self.occurrence = SourceOccurrence.objects.get()

    def parse(self, **kwargs):
        return parse_occurrence(self.occurrence.id,actor=self.actor,storage=self.storage,**kwargs)

    def test_repeat_parse_does_not_add_snapshot_evidence_or_audit(self):
        first = self.parse(); before=(ExtractionSnapshot.objects.count(),Evidence.objects.count(),AuditEvent.objects.count())
        self.assertEqual(first.id,self.parse().id)
        self.assertEqual(before,(ExtractionSnapshot.objects.count(),Evidence.objects.count(),AuditEvent.objects.count()))

    def test_new_version_keeps_old_snapshot_and_old_evidence(self):
        old = self.parse(); new = self.parse(parser_version='fixture-next-version')
        self.assertNotEqual(old.id,new.id); self.assertEqual(ExtractionSnapshot.objects.count(),2)
        old.state='failed'
        with self.assertRaises(ValidationError):old.save()

    def test_permission_required_and_no_business_price_or_grant_created(self):
        other=User.objects.create_user(username='fixture-no-permission')
        with self.assertRaises(IngestionError):parse_occurrence(self.occurrence.id,actor=other,storage=self.storage)
        self.parse()
        from backend.core.models import PriceRevision,PricePublication,SourceGrant
        self.assertEqual((PriceRevision.objects.count(),PricePublication.objects.count(),SourceGrant.objects.count()),(0,0,0))

    def test_corrupt_source_refused_even_after_previous_success(self):
        self.parse(); (self.storage.root/self.occurrence.asset.storage_key).write_bytes(b'corrupt')
        with self.assertRaises(IngestionError) as caught:self.parse()
        self.assertEqual(caught.exception.code,'controlled_copy_corrupt')

    def test_corrupt_saved_payload_refused(self):
        snap=self.parse(); ExtractionSnapshot.objects.filter(pk=snap.pk).update(payload={'state':'parsed'})
        with self.assertRaises(IngestionError) as caught:self.parse()
        self.assertEqual(caught.exception.code,'extraction_payload_corrupt')

    def test_partial_extraction_not_usable_as_price_field_proof(self):
        from scripts.model.map_candidates import seed_candidates
        from backend.core.models import PriceRevision,publication_blockers
        seed_candidates(); price=PriceRevision.objects.first()
        proof=Evidence.objects.create(occurrence=price.primary_evidence.occurrence,key='fixture-partial',locator={'kind':'excel','worksheet':'partial','cell_range':'A1'},locator_raw='A1',extraction_method='fixture',extraction_version='fixture',raw_observation={'extraction_state':'partial'})
        price.field_evidence={'price':str(proof.id)}
        self.assertIn('field_evidence_incomplete_extraction:price',publication_blockers(price))

    def test_rejected_parser_release_cannot_be_reused_or_used_as_field_proof(self):
        with self.assertRaises(IngestionError) as caught:self.parse(parser_version='T07-native-v1')
        self.assertEqual(caught.exception.code,'parser_release_rejected')
        from scripts.model.map_candidates import seed_candidates
        from backend.core.models import PriceRevision,publication_blockers
        seed_candidates();price=PriceRevision.objects.first()
        proof=Evidence.objects.create(occurrence=price.primary_evidence.occurrence,key='fixture-rejected',locator={'kind':'body','block':'B1'},locator_raw='B1',extraction_method='source_preserving_parser',extraction_version='T07-native-v1',raw_observation={'extraction_state':'parsed'})
        price.field_evidence={'price':str(proof.id)}
        self.assertIn('field_evidence_parser_release_rejected:price',publication_blockers(price))

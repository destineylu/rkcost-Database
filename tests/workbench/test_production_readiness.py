"""Release gates on isolated fixtures, never human business approval."""
import io,tempfile,zipfile
from pathlib import Path
from django.test import TestCase,Client,override_settings
from django.contrib.auth import get_user_model
from backend.quotation import services as quotes
from backend.quotation.boq import rows_from_boq
from backend.quotation.export import export_quote
from backend.ingestion.storage import IngestionError
from scripts.ingest_native_reorganized_excel import iter_workbook
from openpyxl import Workbook,load_workbook

@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ProductionReadinessTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.options=override_settings(WORKBENCH_ROOT=self.root);self.options.enable();self.addCleanup(self.options.disable)
    def test_quote_export_user_formula_is_literal_and_own_formulas_preserved(self):
        actor=get_user_model().objects.create_user('release-fixture');quote=quotes.create(actor,'=1+2')
        quotes.manual_add(actor,quote.pk,1,name='=HYPERLINK("https://external.invalid","x")',specification='=1+2',unit='台',quantity='2',unit_price='3',discipline='other',notes='=1+2')
        quote.refresh_from_db();book=load_workbook(io.BytesIO(export_quote(quote)),data_only=False)
        sheet=book['工程报价书']
        self.assertEqual(sheet['B2'].data_type,'s');self.assertEqual(sheet['C8'].data_type,'s')
        self.assertEqual(sheet['D8'].data_type,'s');self.assertEqual(sheet['J8'].data_type,'s')
        self.assertEqual(sheet['H8'].value,'=ROUND(F8*G8,2)')
        self.assertEqual(book['编辑后重算']['B3'].data_type,'f')
        self.assertEqual(quotes.summary(quote)['total'],'6.00')
    def test_real_excel_shape_keeps_order_and_missing_rates(self):
        path=self.root/'normal.xlsx';wb=Workbook();ws=wb.active;ws.append(['项目名称','单位','工程量']);ws.append(['第一项','台',2]);ws.append(['第二项','m2',3]);wb.save(path)
        rows,issues=rows_from_boq(path);self.assertFalse(issues);self.assertEqual([r['name'] for r in rows],['第一项','第二项']);self.assertIsNone(rows[0]['unit_price'])
    def test_known_empty_section_heading_is_not_a_missing_unit_item(self):
        path=self.root/'section.xlsx';wb=Workbook();ws=wb.active;ws.append(['项目名称','单位','工程量']);ws.append(['第一项','台',2]);ws.append(['措施项目',None,None]);wb.save(path)
        rows,issues=rows_from_boq(path);self.assertEqual(issues,[]);self.assertEqual([r['name'] for r in rows],['第一项'])
    def test_real_item_with_quantity_and_missing_unit_still_blocks_import(self):
        path=self.root/'missing.xlsx';wb=Workbook();ws=wb.active;ws.append(['项目名称','单位','工程量']);ws.append(['实际工程项目',None,2]);wb.save(path)
        rows,issues=rows_from_boq(path);self.assertFalse(rows);self.assertTrue(issues)
    def test_disguised_word_archive_is_rejected_before_excel_parser(self):
        path=self.root/'word.xlsx'
        with zipfile.ZipFile(path,'w') as z:z.writestr('[Content_Types].xml','x');z.writestr('word/document.xml','x')
        with self.assertRaises(IngestionError):list(iter_workbook(path))
    def test_zip_traversal_entry_is_rejected(self):
        path=self.root/'traversal.xlsx'
        with zipfile.ZipFile(path,'w') as z:z.writestr('../escape','x');z.writestr('xl/workbook.xml','x');z.writestr('[Content_Types].xml','x')
        with self.assertRaises(IngestionError):list(iter_workbook(path))
        self.assertFalse((self.root.parent/'escape').exists())
    def test_excessive_compression_is_rejected_before_decompression(self):
        path=self.root/'expansion.xlsx'
        with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:z.writestr('xl/workbook.xml','A'*300000);z.writestr('[Content_Types].xml','x')
        with self.assertRaises(IngestionError):list(iter_workbook(path))
    def test_corrupt_xlsx_has_controlled_validation_error(self):
        path=self.root/'corrupt.xlsx';path.write_bytes(b'PKbroken')
        with self.assertRaises(IngestionError):rows_from_boq(path)
    def test_loopback_gate_denies_nonlocal_clients_even_with_null_origin(self):
        self.assertEqual(self.client.get('/login/',REMOTE_ADDR='192.0.2.5',HTTP_ORIGIN='null').status_code,403)
    def test_unknown_host_cannot_use_loopback_session(self):
        self.assertEqual(self.client.get('/login/',HTTP_HOST='external.invalid').status_code,400)

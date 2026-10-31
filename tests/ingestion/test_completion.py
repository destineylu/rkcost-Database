import tempfile,hashlib
from pathlib import Path
from unittest.mock import patch
from django.test import TestCase,override_settings
from backend.core.models import SourceOccurrence,Evidence,NativeExcelSource,PricePublication
from backend.ingestion.completion import register_files,execute,coverage,verified_record

@override_settings(WORKBENCH_MODE='registry')
class CompletionTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.path=self.root/'fixture.pdf';self.path.write_bytes(b'SYNTHETIC FILE INVENTORY NOT REAL CONTRACT')
        self.record={'path':str(self.path),'sha256':hashlib.sha256(self.path.read_bytes()).hexdigest(),'bytes':self.path.stat().st_size,'mtime_ns':self.path.stat().st_mtime_ns,'suffix':'.pdf'}

    def test_file_receipt_is_idempotent_not_extracted_or_approved(self):
        one=register_files([self.record],[self.root]);two=register_files([self.record],[self.root])
        self.assertEqual(one['file_evidence_added'],1);self.assertEqual(two['file_evidence_added'],0)
        evidence=Evidence.objects.get();self.assertEqual(evidence.locator,{'kind':'file'})
        self.assertFalse(evidence.raw_observation['content_extracted']);self.assertIsNone(evidence.occurrence.asset.storage_key)
        self.assertEqual(PricePublication.objects.count(),0)
        self.assertTrue(coverage([self.record])[0]['registry_present'])

    def test_changed_or_outside_source_is_blocked(self):
        with self.assertRaises(ValueError):verified_record({**self.record,'bytes':100000},[self.root])
        with self.assertRaises(ValueError):verified_record(self.record,[self.root/'different-root'])

    def test_explicit_name_variants_do_not_invent_unit_or_mix_comparison_columns(self):
        from backend.ingestion.native_excel_integration import headers,NONITEM
        columns=headers([(1,['编号','产品或部件名称','规格型号','单价','数量','金额'])])
        self.assertIsNotNone(NONITEM.search('电动门+石膏墙总价'));self.assertEqual(columns['name'],1);self.assertEqual(columns['rate'],3);self.assertNotIn('unit',columns)
        comparison=headers([(3,['序号','项目编码','项目名称与特征','计量单位','','送审','','','审定']),
            (4,['','','','','','工程量','综合单价','综合合价','工程量','综合单价','','综合合价'])])
        self.assertIn('ambiguous',comparison);self.assertEqual(comparison['ambiguous']['rate'],[6,9])

    def test_same_content_excel_reuses_existing_candidate_source(self):
        excel=self.root/'same.xlsx';excel.write_bytes(b'SYNTHETIC SAME CONTENT')
        sha=hashlib.sha256(excel.read_bytes()).hexdigest()
        source=NativeExcelSource.objects.create(source_key='a'*64,relative_path='previous.xlsx',original_root=str(self.root),source_sha256=sha,size_bytes=excel.stat().st_size,
            document_stage_candidate='OTHER',project_group_candidate='合成',business_directory='合成',building_hint='UNKNOWN',parser_version='FIXTURE',parsing_state='REGISTERED',findings={'fixture':True})
        record={'path':str(excel),'sha256':sha,'bytes':excel.stat().st_size,'mtime_ns':excel.stat().st_mtime_ns,'suffix':'.xlsx'}
        with patch('backend.ingestion.native_excel_integration.ingest_source') as ingest:
            added,errors=execute([record],[self.root])
        ingest.assert_not_called();self.assertEqual(added['excel_duplicates_linked'],1);self.assertFalse(errors)

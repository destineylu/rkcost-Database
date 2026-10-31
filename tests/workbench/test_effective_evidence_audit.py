"""Audit boundary tests; no production database or original-file writes."""
from django.test import SimpleTestCase
from scripts.data.audit_effective_price_evidence import comparable,decision,number,package

class EffectiveEvidenceAuditTests(SimpleTestCase):
    def setUp(self):
        self.pdf={'item':'管道','spec':'DN100','unit':'m','qty':'2','rate':'100','amount':'200'}
        self.dim=comparable(self.pdf,self.pdf)
        self.ctx=dict.fromkeys(['source_pair','supplier','contract_version','price_stage','pdf_row_truth'],True)
    def classify(self,**kwargs):
        return decision(**dict({'dimensions':self.dim,'context':self.ctx,'has_excel_source':True,
            'source_inventory_verified':True,'source_package_known':True,'globally_matching_item':True,'integrity':True},**kwargs))[0]
    def test_proven_same_context_exact_vector_is_only_coverage(self):
        self.assertEqual(self.classify(),'A')
    def test_contract_code_or_equal_money_never_suffices(self):
        self.assertEqual(self.classify(context={}), 'D')
    def test_different_version_vendor_or_stage_not_merged(self):
        for key in ['supplier','contract_version','price_stage','source_pair','pdf_row_truth']:
            with self.subTest(key=key):self.assertEqual(self.classify(context={**self.ctx,key:False}),'D')
    def test_different_specification_not_merged(self):
        dim=comparable(self.pdf,{**self.pdf,'spec':'DN150'})
        self.assertEqual(self.classify(dimensions=dim),'D')
    def test_numeric_conflict_preserved_only_with_full_identity(self):
        dim=comparable(self.pdf,{**self.pdf,'rate':'101','amount':'202'})
        self.assertEqual(self.classify(dimensions=dim),'C')
        self.assertEqual(self.classify(dimensions=dim,context={}), 'D')
    def test_unparseable_ocr_is_not_real_numeric_conflict(self):
        dim=comparable({**self.pdf,'rate':'泰'},self.pdf)
        self.assertEqual(self.classify(dimensions=dim),'D')
    def test_pdf_only_requires_bounded_verified_source_scope(self):
        params={'context':{},'has_excel_source':False,'globally_matching_item':False}
        self.assertEqual(self.classify(**params),'B')
        self.assertEqual(self.classify(**params,source_package_known=False),'D')
        self.assertEqual(self.classify(**params,source_inventory_verified=False),'D')
    def test_missing_or_corrupt_evidence_cannot_cover_or_archive(self):
        self.assertEqual(self.classify(integrity=False),'D')
        self.assertEqual(self.classify(integrity=False,archive_proof=True),'D')
    def test_nonprice_archive_requires_independent_proof(self):
        self.assertEqual(self.classify(archive_proof=True),'E')
        self.assertEqual(self.classify(context={}), 'D')
    def test_literal_numbers_and_scope_do_not_silently_repair(self):
        self.assertIsNone(number('12,34'));self.assertIsNone(number('200元'));self.assertIsNone(number('NaN'))
        self.assertEqual(number('1,234.00'),1234)
        self.assertNotEqual(package('融科/融科/A座装修改造/001项目/合同/a.pdf'),package('融科/融科/A座装修改造/002项目/合同/a.pdf'))

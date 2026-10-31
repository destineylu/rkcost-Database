"""Only the missing unit-rate adapter; real approvals are never fixtures."""
import hashlib,uuid
from decimal import Decimal
from django.core.exceptions import ValidationError,PermissionDenied
from backend.core.models import NativeExcelPartialPriceEvidence,PriceRevision,PricePublication,SourceGrant
import tests.settlement.test_formal_business as fixture
from scripts.ingest_native_reorganized_excel import load_workbook
from openpyxl import Workbook

class FrameworkUnitRateTests(fixture.FormalBusinessTests):
    # Inherited regression methods deliberately remain in the original class only.
    def setUp(self):
        super().setUp()
        wb=Workbook();ws=wb.active;ws.title='腐蚀管道更换'
        ws.append(['模拟工程框架协议报价清单']);ws.append(['单位：元']);ws.append(['','','','','','','','综合费率',.2])
        ws.append(['序号','项目名称','单位','工程量','综合单价组成明细','','','','综合单价\n（不含增值税）\n（元）\nE=A+B+C+D','备注'])
        ws.append(['','','','','人工费A','主材单价B','辅材及机械费C','管理费、利润、规费\nD=(A+B+C)\n*综合费率'])
        ws.append(['一','装饰工程']);ws.append(['1.1','模拟片状材料拆换','片',1,32.45,0,0,6.49,'38.940000000000005','本次模拟'])
        ws.append(['1.2','模拟安装','m',1,10,20,0,6,36,'本次模拟'])
        wb.save(self.path);sha=hashlib.sha256(self.path.read_bytes()).hexdigest()
        # Rebuild just source and authority fixtures; no preapproved prices.
        from backend.core.models import NativeExcelSource
        from backend.suppliers.models import SupplierQuoteSource
        self.unit_source=NativeExcelSource.objects.create(source_key='e'*64,relative_path=self.path.name,original_root=str(self.root),source_sha256=sha,size_bytes=self.path.stat().st_size,document_stage_candidate='CONTRACT_ATTACHMENT',project_group_candidate='模拟单位价',business_directory='模拟',building_hint='A',parser_version='SIMULATION',parsing_state='NO_SAFE_PRICED_ROWS',findings={'simulation':True})
        SupplierQuoteSource.objects.create(contract=self.ledger,supplier=self.ledger.supplier,excel_source_id='NATIVE:'+str(self.unit_source.pk),confirmation_state='confirmed')
        from backend.pricing import contract_release as release
        self.unit_agreement=release.create_contract_authority(self.owner,self.ledger,self.unit_source,name='模拟复杂单价框架新版本',scope='模拟协议约定的片状材料及安装工程',validity_from='2026-01-01',validity_to='2027-12-31',tax_basis='excluded',supply_mode='contractor_supplied',measurement_basis='按验收合格的实际工程量计量',framework=True,reason='模拟新来源和协议补充版本，仅用于受控适配验收',primary_path=str(self.path),primary_sha=sha,primary_locator={'kind':'excel','worksheet':'腐蚀管道更换','cell_range':'A1:J8'},grant_user_ids=[u.pk for u in self.users.values()],expected_version=self.agreement.pk)
    def unit_submit(self):
        from backend.pricing import framework_unit_rates as units,contract_release as release
        rows=units.preview(self.unit_source)
        return release.submit_native(self.owner,self.unit_agreement.pk,self.unit_source.pk,member_ids=[r.pk for r in rows],source_kind='FRAMEWORK_UNIT_RATE',stage='framework_quote_attachment',business_date='2026-10-25',reason='模拟复杂单位价组成、原件、税费及范围已经核对',idempotency_key=uuid.uuid4(),checked=True)
    def test_unit_preview_does_not_create_quantity_amount_or_evidence(self):
        from backend.pricing import framework_unit_rates as units
        rows=units.preview(self.unit_source);self.assertEqual(len(rows),2)
        self.assertEqual(NativeExcelPartialPriceEvidence.objects.count(),0)
        values=units.values(rows[0]);self.assertIsNone(values['quantity']);self.assertIsNone(values['amount']);self.assertEqual(values['rate'],'38.94');self.assertEqual(values['unit_id'],'piece')
        self.assertEqual(values['components']['raw_cells']['I7'],'38.940000000000005')
    def test_unit_submission_reuses_original_models_and_keeps_nulls(self):
        batch=self.unit_submit();self.assertEqual(NativeExcelPartialPriceEvidence.objects.count(),2);self.assertEqual(PriceRevision.objects.count(),2);self.assertEqual(PricePublication.objects.count(),0)
        for price in PriceRevision.objects.all():
            self.assertIsNone(price.quantity_value);self.assertIsNone(price.amount_value);self.assertIsNone(price.quantity_raw);self.assertIsNone(price.amount_raw);self.assertNotIn('amount',price.field_evidence);self.assertNotIn('quantity',price.field_evidence)
    def test_unit_component_mismatch_and_changed_source_block(self):
        from backend.pricing import framework_unit_rates as units
        book=load_workbook(self.path);book.active['H7']=7;book.save(self.path)
        with self.assertRaises(ValidationError):units.preview(self.unit_source)
    def test_unit_rate_requires_framework_stage_and_explicit_grants(self):
        from backend.pricing import framework_unit_rates as units,contract_release as release
        rows=units.preview(self.unit_source)
        with self.assertRaises(ValidationError):release.submit_native(self.owner,self.unit_agreement.pk,self.unit_source.pk,member_ids=[r.pk for r in rows],source_kind='FRAMEWORK_UNIT_RATE',stage='contract_signed',business_date='2026-10-25',reason='单位价不可伪装普通合同完整工程量清单',idempotency_key=uuid.uuid4(),checked=True)
        SourceGrant.objects.filter(user=self.owner,occurrence__asset__sha256=self.unit_source.source_sha256).update(can_review=False)
        with self.assertRaises(PermissionDenied):self.unit_submit()
    def test_unit_double_review_publish_and_numeric_tamper_rejected(self):
        from backend.pricing import contract_release as release
        batch=self.unit_submit()
        with self.assertRaises(ValidationError):release.publish_native(self.publisher,batch.pk,use_scope='模拟没有双审不得发布单位价',allow_settlement=True,reason='模拟拒绝未经两人独立审核的发布',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        for user,slot in [(self.first,'review_1'),(self.second,'review_2')]:release.review_native(user,batch.pk,slot=slot,outcome='accept',reason='模拟独立核对组成以及数量合价不适用',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        release.publish_native(self.publisher,batch.pk,use_scope='模拟复杂协议单位价用于本版本框架结算',allow_settlement=True,reason='模拟第三人独立发布，未向真实库写入',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        pub=PricePublication.objects.first();self.assertTrue(release.usable_publication(self.owner,pub,settlement=True))
        original_states=dict(pub.price.field_states);changed={**original_states,'quantity':'confirmed'}
        PriceRevision.objects.filter(pk=pub.price_id).update(field_states=changed);pub.price.refresh_from_db()
        self.assertFalse(release.usable_publication(self.owner,pub,settlement=True))
        PriceRevision.objects.filter(pk=pub.price_id).update(field_states=original_states)
        PriceRevision.objects.filter(pk=pub.price_id).update(quantity_value=Decimal('1'),quantity_raw='1');pub.price.refresh_from_db()
        self.assertFalse(release.usable_publication(self.owner,pub,settlement=True))
    def test_real_component_error_is_visible_and_cannot_be_materialized(self):
        from backend.pricing import framework_unit_rates as units
        book=load_workbook(self.path);book.active['H7']=7;book.save(self.path)
        self.unit_source.source_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest()
        rows=units.preview(self.unit_source);self.assertTrue(rows[0].technical_error)
        with self.assertRaises(ValidationError):units.materialize(self.unit_source,[str(rows[0].pk)])
        self.assertEqual(NativeExcelPartialPriceEvidence.objects.count(),0)
    def test_non_profile_headers_and_real_fractional_cents_are_not_guessed(self):
        from backend.pricing import framework_unit_rates as units
        with self.assertRaises(ValidationError):units.cents('38.941')
        book=load_workbook(self.path);book.active['I4']='其他参考含税单价';book.save(self.path);self.unit_source.source_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest()
        with self.assertRaises(ValidationError):units.preview(self.unit_source)
    def test_read_only_unit_page_has_no_fake_amount_or_source_writes(self):
        self.client.force_login(self.owner)
        response=self.client.get(f'/business/contracts/{self.unit_agreement.pk}/prices/{self.unit_source.pk}/submit/?source_kind=FRAMEWORK_UNIT_RATE')
        self.assertEqual(response.status_code,200);self.assertContains(response,'不适用');self.assertContains(response,'组价基数')
        self.assertEqual(NativeExcelPartialPriceEvidence.objects.count(),0);self.assertEqual(PriceRevision.objects.count(),0)
    def test_piece_cannot_use_item_measurement(self):
        from types import SimpleNamespace
        from backend.settlement.services import check_measurement
        proof=SimpleNamespace(extraction_method='native_work_quantity_upload',raw_observation={'fields':{'quantity':'2','unit':'个'}})
        with self.assertRaises(ValidationError):check_measurement(proof,'2','片','piece','片')
        proof.raw_observation['fields']['unit']='片';check_measurement(proof,'2','片','piece','片')
    def test_source_receipt_component_tampering_fails_at_review(self):
        from backend.pricing import contract_release as release
        batch=self.unit_submit();row=NativeExcelPartialPriceEvidence.objects.first();meta=dict(row.source_columns);meta['coefficient_raw']='0.99'
        NativeExcelPartialPriceEvidence.objects.filter(pk=row.pk).update(source_columns=meta)
        with self.assertRaises(ValidationError):release.checked_prices(batch,self.first)
    def test_explicit_excluded_tax_table_cannot_claim_included_tax(self):
        from backend.core.models import ContractVersion
        snapshot={**self.unit_agreement.snapshot,'tax_basis':'included'}
        ContractVersion.objects.filter(pk=self.unit_agreement.pk).update(snapshot=snapshot)
        with self.assertRaisesMessage(ValidationError,'不含增值税'):self.unit_submit()

# Inherit fixture helpers, not all 23 unrelated existing regression methods.
for _name in list(fixture.FormalBusinessTests.__dict__):
    if _name.startswith('test_') and _name not in FrameworkUnitRateTests.__dict__:setattr(FrameworkUnitRateTests,_name,None)

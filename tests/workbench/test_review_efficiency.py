import uuid
from types import SimpleNamespace
from decimal import Decimal
from django.test import TestCase,SimpleTestCase,override_settings
from django.core.exceptions import ValidationError
from backend.pricing.native_technical import inspect,represent
from backend.pricing import contract_release as release
from backend.core.models import NativeExcelPriceCandidate,ContractPriceSubmission,ReviewDecision,PricePublication
from tests.settlement import test_formal_business as fixture

def row(**kwargs):
    return SimpleNamespace(pk=uuid.uuid4(),item_name='精确原始项目',specification='',unit='m2',quantity_raw='1053',unit_price_raw='2.2',amount_raw='2316.6',
        source_row=4,worksheet='原表',source_columns={'qty':1,'rate':2,'amount':3},row_fingerprint='a'*64,technical_resolution=None,**kwargs)

class NativeTechnicalTests(SimpleTestCase):
    def test_existing_passed_projection_keeps_original_shape(self):
        values=release.source_values(row())
        self.assertNotIn('technical_normalization',values)
        self.assertEqual(values['amount'],'2316.6')
    def test_amount_cent_projection_retains_original_long_decimal(self):
        r=row();r.amount_raw='2316.6000000000004'
        values=release.source_values(r)
        self.assertEqual(values['amount'],'2316.60')
        self.assertEqual(values['technical_normalization']['changes'][0]['raw'],r.amount_raw)
        self.assertFalse(values['technical_normalization']['business_approved'])
    def test_rate_and_quantity_are_never_nonzero_rounded(self):
        for field in ['unit_price_raw','quantity_raw']:
            r=row();setattr(r,field,'2.2000000000004')
            self.assertRaises(ValidationError,release.source_values,r)
    def test_trailing_zero_normalization_is_exact(self):
        number,change=represent('2.2000000000000','rate')
        self.assertEqual(number,Decimal('2.2'));self.assertEqual(change['effective'],'2.2')
    def test_explicit_unit_alias_and_unknown_or_scaled_units(self):
        r=row();r.unit='M2';v=release.source_values(r)
        self.assertEqual(v['unit_id'],'m2');self.assertEqual(v['unit_raw'],'M2')
        for unit in ['Nos','Sum','100m','kg','t','???']:
            r.unit=unit;self.assertFalse(inspect(r)['ok'])
    def test_all_independent_problems_reported_and_no_money_repair(self):
        r=row();r.unit='???';r.unit_price_raw='0';r.amount_raw='999'
        self.assertEqual({i['kind'] for i in inspect(r)['issues']},{'unit','numeric','arithmetic'})
        self.assertRaises(ValidationError,release.source_values,r)
    def test_cent_difference_nan_or_oversize_stays_blocked(self):
        for amount in ['2316.61','NaN','Infinity','1000000000000000000']:
            r=row();r.amount_raw=amount;self.assertFalse(inspect(r)['ok'])

@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ContractQueueTests(TestCase):
    setUp=fixture.FormalBusinessTests.setUp
    submit=fixture.FormalBusinessTests.submit
    def test_default_is_actionable_batches_and_role_moves_independently(self):
        batch=self.submit();self.client.force_login(self.first)
        response=self.client.get('/review-center/')
        self.assertEqual(response.status_code,200);self.assertEqual(response.context['batch_count'],1)
        self.assertNotContains(response,'PDF差异按来源分组')
        release.review_native(self.first,batch.pk,slot='review_1',outcome='accept',reason='隔离测试第一人独立核查完整证据',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        self.assertEqual(self.client.get('/review-center/').context['batch_count'],0)
        self.client.force_login(self.second);self.assertEqual(self.client.get('/review-center/').context['batch_count'],1)
        self.client.force_login(self.owner);self.assertEqual(self.client.get('/review-center/').context['batch_count'],0)
    def test_summary_exclusions_frozen_and_progress_does_not_approve(self):
        batch=release.submit_native(self.owner,self.agreement.pk,self.source.pk,member_ids=[str(self.rows[0].pk)],stage='contract_attachment_candidate',business_date='2026-01-01',reason='隔离测试明确本批选取及排除范围',idempotency_key=uuid.uuid4(),checked=True)
        summary=batch.payload['technical_summary'];self.assertEqual(summary['selected_count'],1)
        self.assertEqual(summary['excluded_count'],1);self.assertFalse(summary['business_approved'])
        self.assertEqual(ReviewDecision.objects.count(),0);self.assertEqual(PricePublication.objects.count(),0)
        self.client.force_login(self.first);self.assertContains(self.client.get(f'/business/price-batches/{batch.pk}/'),'本批冻结技术摘要')
    def test_unknown_units_only_in_exceptions_not_default_source_dump(self):
        NativeExcelPriceCandidate.objects.create(source=self.source,worksheet='清单',source_row=99,table_header_row=1,item_name='异常单位专项',specification='',unit='100m',quantity_raw='2',unit_price_raw='3',amount_raw='6',recomputed_amount='6',amount_check='MONEY_MATCH',source_columns={'qty':4,'rate':5,'amount':6},price_stage_candidate='CONTRACT_ATTACHMENT',row_fingerprint='f'*64)
        self.client.force_login(self.owner)
        response=self.client.get('/review-center/?mode=exceptions')
        self.assertEqual(response.status_code,200);self.assertEqual(response.context['exception_count'],1)
        self.assertContains(response,'按合同来源集中处理')
        self.assertContains(self.client.get('/review-center/?mode=exceptions&source='+str(self.source.pk)),'异常单位专项')
        self.assertNotContains(self.client.get('/review-center/'),'异常单位专项')
        self.assertEqual(ContractPriceSubmission.objects.count(),0)
    def test_forced_exception_is_atomic_no_partial_submission(self):
        bad=NativeExcelPriceCandidate.objects.create(source=self.source,worksheet='清单',source_row=99,table_header_row=1,item_name='异常金额',specification='',unit='台',quantity_raw='2',unit_price_raw='3',amount_raw='999',recomputed_amount='6',amount_check='MONEY_MISMATCH_REVIEW',source_columns={'qty':4,'rate':5,'amount':6},price_stage_candidate='CONTRACT_ATTACHMENT',row_fingerprint='f'*64)
        self.assertRaises(ValidationError,release.submit_native,self.owner,self.agreement.pk,self.source.pk,member_ids=[str(self.rows[0].pk),str(bad.pk)],stage='contract_attachment_candidate',business_date='2026-01-01',reason='隔离测试强行混入异常必须整批拒绝',idempotency_key=uuid.uuid4(),checked=True)
        self.assertEqual(ContractPriceSubmission.objects.count(),0)
        self.assertEqual(ReviewDecision.objects.count(),0)
    def test_pending_rows_not_offered_twice_and_return_releases_them(self):
        batch=self.submit();self.client.force_login(self.owner)
        url=f'/business/contracts/{self.agreement.pk}/prices/{self.source.pk}/submit/'
        self.assertEqual(len(self.client.get(url).context['clean_rows']),0)
        release.review_native(self.first,batch.pk,slot='review_1',outcome='needs_evidence',reason='隔离核验退回后允许新批次重新准备',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        self.assertEqual(len(self.client.get(url).context['clean_rows']),2)
    def test_replaced_batch_not_offered_as_actionable(self):
        old=self.submit();new=self.submit()
        self.client.force_login(self.first)
        r=self.client.get('/review-center/')
        self.assertEqual(r.context['batch_count'],1)
        self.assertEqual(r.context['batches'][0]['batch'].pk,new.pk)

import uuid
from django.test import TestCase,override_settings
from backend.core.models import AuditEvent,ReviewDecision,PricePublication
from tests.settlement import test_formal_business as fixture


@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ReviewPreparationTests(TestCase):
    setUp=fixture.FormalBusinessTests.setUp
    submit=fixture.FormalBusinessTests.submit
    def url(self):return f'/business/contracts/{self.agreement.pk}/prices/{self.source.pk}/submit/'
    def fields(self):return {'action':'save_progress','source_kind':'NATIVE','member_ids':[str(self.rows[0].pk)],'reason':'尚在核对，保留本人选择与备注','request_key':str(uuid.uuid4()),'expected_progress':''}
    def test_selection_survives_logout_without_approval_or_automatic_ack(self):
        self.client.force_login(self.owner);r=self.client.post(self.url(),self.fields());self.assertEqual(r.status_code,302)
        self.client.logout();self.assertTrue(self.client.login(username=self.owner.username,password='synthetic-only-pass'))
        r=self.client.get(self.url());self.assertEqual(r.status_code,200)
        self.assertTrue(r.context['clean_rows'][0]['selected']);self.assertFalse(r.context['form'].initial['checked'])
        self.assertEqual(r.context['form'].initial['reason'],'尚在核对，保留本人选择与备注')
        self.assertEqual(ReviewDecision.objects.count(),0);self.assertEqual(PricePublication.objects.count(),0)
    def test_original_source_detail_opens_from_review_page(self):
        self.client.force_login(self.owner)
        response=self.client.get(f'/price-candidates/native-excel/source/{self.source.pk}/')
        self.assertEqual(response.status_code,200);self.assertContains(response,self.source.source_sha256)
        response=self.client.get(f'/price-candidates/native-excel/source/{self.source.pk}/?download=original')
        import hashlib
        self.assertEqual(hashlib.sha256(b''.join(response.streaming_content)).hexdigest(),self.source.source_sha256)
        self.client.force_login(self.first)
        from backend.core.models import SourceGrant
        SourceGrant.objects.filter(user=self.first).delete()
        self.assertEqual(self.client.get(f'/price-candidates/native-excel/source/{self.source.pk}/?download=original').status_code,403)
    def test_progress_is_per_actor_and_stale_page_cannot_overwrite(self):
        self.client.force_login(self.owner);data=self.fields();self.assertEqual(self.client.post(self.url(),data).status_code,302)
        self.assertEqual(self.client.post(self.url(),data).status_code,302)  # idempotent retry
        data['request_key']=str(uuid.uuid4());self.assertEqual(self.client.post(self.url(),data).status_code,400)
        self.assertEqual(AuditEvent.objects.filter(operation='review.preparation.selection').count(),1)
    def test_arbitrary_or_other_source_member_cannot_be_saved(self):
        self.client.force_login(self.owner);data=self.fields();data['member_ids']=[str(uuid.uuid4())]
        self.assertEqual(self.client.post(self.url(),data).status_code,400)
        self.assertEqual(AuditEvent.objects.filter(operation='review.preparation.selection').count(),0)
    def test_read_only_reviewer_cannot_save_coordinator_selection(self):
        self.client.force_login(self.first);self.assertEqual(self.client.post(self.url(),self.fields()).status_code,403)
    def test_batch_note_is_private_and_does_not_approve(self):
        batch=self.submit();url=f'/business/price-batches/{batch.pk}/'
        self.client.force_login(self.first)
        data={'save_progress':'yes','reason':'第一审核人私有未提交核对备注','request_key':str(uuid.uuid4()),'expected_progress':''}
        self.assertEqual(self.client.post(url,data).status_code,302)
        self.client.logout();self.client.force_login(self.first);self.assertContains(self.client.get(url),'第一审核人私有未提交核对备注')
        self.client.force_login(self.second);self.assertNotContains(self.client.get(url),'第一审核人私有未提交核对备注')
        self.assertEqual(ReviewDecision.objects.count(),0);self.assertEqual(PricePublication.objects.count(),0)
    def test_source_only_coordinator_cannot_save_independent_reviewer_note(self):
        batch=self.submit();self.client.force_login(self.owner)
        r=self.client.post(f'/business/price-batches/{batch.pk}/',{'save_progress':'yes','reason':'不能冒充审核权限','request_key':str(uuid.uuid4())})
        self.assertEqual(r.status_code,403)
    def test_invalid_line_separated_and_not_selectable(self):
        from backend.core.models import NativeExcelPriceCandidate
        NativeExcelPriceCandidate.objects.create(source=self.source,worksheet='清单',source_row=99,table_header_row=1,item_name='模拟异常项',specification='',unit='台',quantity_raw='2',unit_price_raw='3',amount_raw='999',recomputed_amount='6',amount_check='MONEY_MISMATCH_REVIEW',source_columns={'name':1,'qty':4,'rate':5,'amount':6},price_stage_candidate='CONTRACT_ATTACHMENT',row_fingerprint='f'*64)
        self.client.force_login(self.owner);r=self.client.get(self.url())
        self.assertEqual(len(r.context['clean_rows']),2);self.assertEqual(len(r.context['exception_rows']),1)
        self.assertContains(r,'id="exception-price-lines"')

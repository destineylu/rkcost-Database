"""Full core reference lifecycle with real parsed synthetic originals, memory SQLite."""
import copy
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch
from django.contrib.auth.models import User, Permission
from django.test import TestCase, override_settings, Client
from django.utils import timezone
from backend.core.models import (PriceRevision,PricePublication,ReviewDecision,AuditEvent,
    Evidence,ContractVersion,SourceGrant,DocumentLinkRevision,PriceDraftRevision)
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from backend.pricing import workflow as flow
from backend.pricing.access import authorized_candidate
from backend.pricing.drafts import save_draft
from scripts.price_workflow.fixtures import make,grant_permissions,CANDIDATE


class WorkflowTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        override=override_settings(WORKBENCH_ROOT=self.root);override.enable();self.addCleanup(override.disable)
        self.loader=grant_permissions(User.objects.create_user('loader'),['add_sourceasset','add_extractionsnapshot'])
        self.first=grant_permissions(User.objects.create_user('first'),['add_pricedraftrevision','propose_contract_authority',
            'confirm_contract_authority','add_catalogchange','confirm_catalog_link'])
        self.second=grant_permissions(User.objects.create_user('second'),['add_reviewdecision'])
        self.approver=grant_permissions(User.objects.create_user('approver'),['add_reviewdecision','publish_price'])
        self.reader=User.objects.create_user('reader')
        self.fixture=make(self.root,loader=self.loader,first=self.first,second=self.second,approver=self.approver,reader=self.reader,values=getattr(self,'fixture_values',None))
        self.entry=authorized_candidate(self.first,CANDIDATE)

    def submit_payload(self):
        previous=flow.latest(CANDIDATE)
        draft=flow.current_draft(self.entry['packet'])
        return {'fields':copy.deepcopy(self.fixture['fields']),'reason':'合成 E2=120.00，已逐项核对，非业务审批',
            'checked':True,'base_sha256':canonical_digest(self.entry['packet']),
            'expected_price_id':str(previous.id) if previous else None,'expected_draft_id':str(draft.id) if draft else None,
            'idempotency_key':str(uuid.uuid4())}

    def action(self,price,action='second',outcome='accept',fields=None):
        return {'action':action,'outcome':outcome,'fields':copy.deepcopy(self.fixture['fields']) if fields is None and action=='second' and outcome=='accept' else (fields or {}),
            'reason':'合成原件独立核对，仅用于工程验收','checked':True,
            'expected_sha256':price.snapshot_sha256,'idempotency_key':str(uuid.uuid4())}

    def submit(self): return flow.submit(self.first,CANDIDATE,self.submit_payload())

    def publish(self,price=None):
        price=price or self.submit()
        flow.act(self.second,price.id,self.action(price))
        return flow.act(self.approver,price.id,self.action(price,'publish'))

    def rejected(self,fn,code=None):
        before=tuple(m.objects.count() for m in [PriceRevision,ReviewDecision,PricePublication,AuditEvent])
        with self.assertRaises(IngestionError) as caught: fn()
        if code:self.assertEqual(caught.exception.code,'workflow_'+code)
        self.assertEqual(before,tuple(m.objects.count() for m in [PriceRevision,ReviewDecision,PricePublication,AuditEvent]))

    def test_complete_same_contract_reference_and_exact_provenance(self):
        pub=self.publish();price=pub.price
        self.assertEqual(price.unit_price_raw,'120.00')
        self.assertEqual(price.source_snapshot['label']['fields']['unit_price_raw']['locator']['cell_range'],'E2')
        self.assertEqual(price.field_evidence['price'],self.fixture['row_proof_id'])
        self.assertEqual(pub.approved_scope['purpose'],'historical_unit_reference')
        self.assertFalse(pub.approved_scope['settlement_approved'])
        self.assertTrue(flow.reference_state(self.reader,price)['usable'])

    def test_same_person_cannot_second_or_publish(self):
        price=self.submit();self.first=grant_permissions(self.first,['add_reviewdecision','publish_price'])
        self.rejected(lambda:flow.act(self.first,price.id,self.action(price)),'independent_people_required')
        flow.act(self.second,price.id,self.action(price))
        self.rejected(lambda:flow.act(self.first,price.id,self.action(price,'publish')),'independent_people_required')

    def test_second_reviewer_cannot_approve(self):
        price=self.submit();flow.act(self.second,price.id,self.action(price))
        self.second=grant_permissions(self.second,['publish_price'])
        self.rejected(lambda:flow.act(self.second,price.id,self.action(price,'publish')),'independent_people_required')

    def test_disagreement_blocks_until_independent_arbitration(self):
        price=self.submit();p=self.action(price);p['fields']['unit_price_raw']['value']='121.00'
        flow.act(self.second,price.id,p)
        self.rejected(lambda:flow.act(self.approver,price.id,self.action(price,'publish')),'arbitration_required')
        arb=flow.act(self.approver,price.id,self.action(price,'arbitration'))
        self.assertEqual(arb.label,price.source_snapshot['label'])
        pub=flow.act(self.approver,price.id,self.action(price,'publish'))
        self.assertEqual(pub.price.unit_price_raw,'120.00')

    def test_reject_and_resubmit_preserves_history_requires_new_second(self):
        old=self.submit();flow.act(self.second,old.id,self.action(old,outcome='reject'))
        self.rejected(lambda:flow.act(self.approver,old.id,self.action(old,'publish')),'accepted_second_required')
        new=self.submit();self.assertEqual(new.supersedes_id,old.id)
        self.rejected(lambda:flow.act(self.approver,new.id,self.action(new,'publish')),'accepted_second_required')
        self.publish(new);self.assertEqual(old.reviews.get(slot='review_2').outcome,'reject')
        self.assertFalse(flow.reference_state(self.reader,old)['usable'])

    def test_needs_evidence_cannot_be_arbitrated_to_accept(self):
        price=self.submit();flow.act(self.second,price.id,self.action(price,outcome='needs_evidence'))
        self.rejected(lambda:flow.act(self.approver,price.id,self.action(price,'arbitration')),'accepted_second_required')

    def test_reader_cannot_submit_review_publish(self):
        self.rejected(lambda:flow.submit(self.reader,CANDIDATE,self.submit_payload()),'unavailable')
        price=self.submit()
        self.rejected(lambda:flow.act(self.reader,price.id,self.action(price)),'unavailable')
        self.rejected(lambda:flow.act(self.reader,price.id,self.action(price,'publish')),'unavailable')

    def test_duplicate_submit_review_publish_are_idempotent(self):
        payload=self.submit_payload();price=flow.submit(self.first,CANDIDATE,payload)
        self.assertEqual(flow.submit(self.first,CANDIDATE,payload).id,price.id)
        payload=self.action(price);review=flow.act(self.second,price.id,payload)
        self.assertEqual(flow.act(self.second,price.id,payload).id,review.id)
        payload=self.action(price,'publish');pub=flow.act(self.approver,price.id,payload)
        self.assertEqual(flow.act(self.approver,price.id,payload).id,pub.id)
        self.assertEqual(PricePublication.objects.count(),1)

    def test_idempotency_key_conflict_is_rejected(self):
        payload=self.submit_payload();flow.submit(self.first,CANDIDATE,payload);payload['reason']='changed'
        self.rejected(lambda:flow.submit(self.first,CANDIDATE,payload),'idempotency_conflict')

    def test_stale_submission_and_action_fail_without_partial_save(self):
        payload=self.submit_payload();self.submit()
        self.rejected(lambda:flow.submit(self.first,CANDIDATE,payload),'stale_revision')
        price=flow.latest(CANDIDATE);p=self.action(price);p['expected_sha256']='0'*64
        self.rejected(lambda:flow.act(self.second,price.id,p),'stale_revision')

    def test_wrong_contract_proof_and_wrong_cell_are_rejected(self):
        payload=self.submit_payload();payload['fields']['unit_price_raw']['locator']['cell_range']='F2'
        self.rejected(lambda:flow.submit(self.first,CANDIDATE,payload),'field_locator')
        payload=self.submit_payload();payload['fields']['currency']['locator']['cell_range']='XX999'
        self.rejected(lambda:flow.submit(self.first,CANDIDATE,payload),'field_locator')

    def test_original_decimal_never_rounded_or_ai_replaced(self):
        for value in ['120.01','120.00000000000','NaN','1e2',120.0]:
            payload=self.submit_payload();payload['fields']['unit_price_raw']['value']=value
            self.rejected(lambda:flow.submit(self.first,CANDIDATE,payload))

    def test_unknown_basis_and_date_outside_authority_fail(self):
        for key,value in [('tax_basis','unknown'),('currency','USD'),('business_date','2027-01-01')]:
            payload=self.submit_payload();payload['fields'][key]['value']=value
            self.rejected(lambda:flow.submit(self.first,CANDIDATE,payload))

    def test_explicit_check_and_reason_required(self):
        p=self.submit_payload();p['checked']=False
        self.rejected(lambda:flow.submit(self.first,CANDIDATE,p),'explicit_check_required')
        p=self.submit_payload();p['reason']=' '
        self.rejected(lambda:flow.submit(self.first,CANDIDATE,p),'reason_required')

    def test_audit_failure_rolls_back_entire_submit(self):
        before=(PriceRevision.objects.count(),ReviewDecision.objects.count())
        with patch('backend.pricing.workflow.audit',side_effect=RuntimeError('fixture audit failure')):
            with self.assertRaises(RuntimeError):self.submit()
        self.assertEqual(before,(PriceRevision.objects.count(),ReviewDecision.objects.count()))

    def test_publication_audit_failure_rolls_back(self):
        price=self.submit();flow.act(self.second,price.id,self.action(price))
        with patch('backend.pricing.workflow.audit',side_effect=RuntimeError('fixture audit failure')):
            with self.assertRaises(RuntimeError):flow.act(self.approver,price.id,self.action(price,'publish'))
        self.assertEqual(PricePublication.objects.count(),0)

    def test_revoked_reviewer_or_approver_stops_new_use(self):
        pub=self.publish()
        SourceGrant.objects.filter(user=self.second,occurrence_id=self.fixture['source_ids'][0]).update(revoked_at=timezone.now())
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])
        self.assertEqual(PricePublication.objects.count(),1)

    def test_removed_publish_permission_stops_new_use(self):
        pub=self.publish();self.approver.user_permissions.clear()
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_source_file_corruption_stops_new_use(self):
        pub=self.publish();proof=pub.price.primary_evidence
        path=self.root/'evidence'/proof.occurrence.asset.storage_key
        path.write_bytes(b'changed original fixture')
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_source_proof_or_model_bulk_tampering_stops_use(self):
        pub=self.publish();PriceRevision.objects.filter(pk=pub.price_id).update(unit_price_raw='999',unit_price_value='999')
        price=flow.authorized_price(self.reader,pub.price_id)
        self.assertFalse(flow.reference_state(self.reader,price)['usable'])

    def test_supporting_evidence_mutation_stops_use(self):
        pub=self.publish();pub.price.supporting_evidence.clear()
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_new_contract_version_and_changed_binding_stop_use(self):
        pub=self.publish();contract=pub.price.line.contract
        ContractVersion.objects.create(cluster=contract.cluster,version=contract.version+1,supersedes=contract,
            name='new fixture candidate',primary_evidence=contract.primary_evidence)
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_new_draft_stops_old_publication(self):
        pub=self.publish();p=self.entry['packet'];field=next(f for f in p['fields'] if f['key']=='name')
        save_draft(self.first,CANDIDATE,{'base_sha256':canonical_digest(p),'expected_revision_id':None,
            'idempotency_key':str(uuid.uuid4()),'operation':'value','field':'name','value':'new pending observation',
            'reason':'合成草稿变更，旧批准应失效','evidence_id':field['evidence_id'],'locator':field['locator']})
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_blind_second_direct_url_bypass_is_blocked(self):
        payload=self.submit_payload();payload['reason']='FIRST-SECRET-MUST-STAY-HIDDEN'
        price=flow.submit(self.first,CANDIDATE,payload)
        self.client.force_login(self.second)
        for url in [f'/price-review/{price.id}/','/price-review/',f'/price-candidates/{CANDIDATE}/']:
            response=self.client.get(url);self.assertEqual(response.status_code,200)
            self.assertNotContains(response,'FIRST-SECRET-MUST-STAY-HIDDEN')
        self.assertEqual(self.client.get(f'/price-candidates/{CANDIDATE}/history/').status_code,404)
        self.assertEqual(self.client.get(f'/price-candidates/{CANDIDATE}/edit/').status_code,404)
        self.assertEqual(self.client.get(f'/price-candidates/{CANDIDATE}/submit/').status_code,404)
        flow.act(self.second,price.id,self.action(price))
        self.assertContains(self.client.get(f'/price-review/{price.id}/'),'FIRST-SECRET-MUST-STAY-HIDDEN')

    def test_ui_readonly_and_csrf(self):
        price=self.submit();self.client.force_login(self.reader)
        response=self.client.get(f'/price-review/{price.id}/');self.assertEqual(response.status_code,200)
        self.assertNotContains(response,'提交独立二审')
        self.assertEqual(self.client.get(f'/price-candidates/{CANDIDATE}/submit/').status_code,404)
        client=Client(enforce_csrf_checks=True);client.force_login(self.second)
        self.assertEqual(client.post(f'/price-review/{price.id}/',{'action':'second'}).status_code,403)

    def test_http_post_success_and_escape(self):
        from backend.workbench.workflow_views import options
        entry,contract=flow.context(self.first,CANDIDATE);choices=options(self.first,entry,contract)
        data={**self.submit_payload(),'reason':'<script>fixture</script>','checked':'yes'}
        data.pop('fields')
        for k,f in self.fixture['fields'].items():
            data[k]=f['value'];data[k+'_proof']=next(c['token'] for c in choices if c['id']==f['evidence_id'] and c['locator']==f['locator'])
        data['expected_price_id']='';data['expected_draft_id']='';self.client.force_login(self.first)
        response=self.client.post(f'/price-candidates/{CANDIDATE}/submit/',data)
        self.assertEqual(response.status_code,302)
        response=self.client.get(response['Location']);self.assertContains(response,'&lt;script&gt;fixture&lt;/script&gt;')
        self.assertNotContains(response,'<script>fixture</script>')

    def test_original_proof_change_stops_publication(self):
        price=self.submit();flow.act(self.second,price.id,self.action(price))
        Evidence.objects.filter(pk=price.line.contract.primary_evidence_id).update(raw_text='changed fixture paragraph')
        self.rejected(lambda:flow.act(self.approver,price.id,self.action(price,'publish')),'proof_changed')

    def test_changed_current_binding_stops_use(self):
        pub=self.publish()
        DocumentLinkRevision.objects.filter(occurrence_id=self.fixture['source_ids'][1],next_revision__isnull=True).update(state='candidate')
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_revoked_source_read_grant_returns_unavailable(self):
        price=self.submit();SourceGrant.objects.filter(user=self.reader,occurrence_id=self.fixture['source_ids'][0]).update(revoked_at=timezone.now())
        self.rejected(lambda:flow.authorized_price(self.reader,price.id),'unavailable')

    def test_native_issue_or_scan_is_never_publishable(self):
        from backend.pricing.package import load_package,write_package
        for kind,issues in [('visual_summary_not_verbatim',[]),('original_saved_excel_cells',['numeric_token_difference'])]:
            package=load_package(self.root/'price-candidates');packet=package['records'][0]
            packet['text_kind']=kind;packet['fields'][4]['issues']=issues
            write_package(self.root/'price-candidates',package)
            # Either candidate evidence mapping or clean-source gate must refuse.
            with self.assertRaises(IngestionError):self.submit()
        self.assertEqual(PriceRevision.objects.count(),0)

    def test_changed_review_hash_stops_reference(self):
        pub=self.publish();ReviewDecision.objects.filter(pk=pub.review_2_id).update(label_sha256='0'*64)
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_deactivated_first_reviewer_stops_reference(self):
        pub=self.publish();User.objects.filter(pk=self.first.pk).update(is_active=False)
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_duplicate_second_slot_and_no_second_publish_refused(self):
        price=self.submit()
        self.rejected(lambda:flow.act(self.approver,price.id,self.action(price,'publish')),'accepted_second_required')
        flow.act(self.second,price.id,self.action(price))
        self.rejected(lambda:flow.act(self.approver,price.id,self.action(price)),'review_slot_used')

    def test_changed_approved_scope_or_authority_cannot_be_used(self):
        pub=self.publish();scope=copy.deepcopy(pub.approved_scope);scope['scope']={'description':'unauthorized scope'}
        PricePublication.objects.filter(pk=pub.id).update(approved_scope=scope)
        self.assertFalse(flow.reference_state(self.reader,pub.price)['usable'])

    def test_blind_second_cannot_read_old_version_first_answer(self):
        old=self.submit();flow.act(self.second,old.id,self.action(old,outcome='reject'));new=self.submit()
        self.client.force_login(self.second)
        self.assertEqual(self.client.get(f'/price-review/{old.id}/').status_code,404)
        self.assertContains(self.client.get(f'/price-review/{new.id}/'),'第一人的数值、草稿和说明在提交前隐藏')


class UnknownOriginalQuantityTests(TestCase):
    fixture_values={'quantity_raw':None,'amount_raw':None}
    setUp=WorkflowTests.setUp
    submit_payload=WorkflowTests.submit_payload
    submit=WorkflowTests.submit
    action=WorkflowTests.action
    publish=WorkflowTests.publish
    rejected=WorkflowTests.rejected

    def test_unknown_original_quantities_remain_null_without_blocking_unit_reference(self):
        pub=self.publish()
        self.assertIsNone(pub.price.quantity_value);self.assertIsNone(pub.price.amount_value)
        self.assertEqual(pub.price.field_states['quantity'],'unknown')
        self.assertTrue(flow.reference_state(self.reader,pub.price)['usable'])

    def test_blank_original_cannot_be_filled_with_zero(self):
        payload=self.submit_payload();payload['fields']['quantity_raw']['value']='0'
        self.rejected(lambda:flow.submit(self.first,CANDIDATE,payload),'original_value_differs')

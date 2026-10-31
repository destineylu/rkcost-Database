"""Authority HTML commands, permissions, stale state, provenance and no price promotion."""
import copy
import uuid
from unittest.mock import patch
from django.test import TestCase
from django.core import signing
from django.urls import reverse
from django.contrib.auth.models import Permission
from django.utils import timezone
from backend.core.models import ContractVersion, SourceGrant, Evidence, AuditEvent, PricePublication
from backend.catalog.authority import save_authority
from backend.workbench import authority_views as ui
from tests.catalog import test_authority_service as fixtures

class AuthorityUITests(TestCase):
    setUp=fixtures.AuthorityServiceTests.setUp
    payload=fixtures.AuthorityServiceTests.payload

    def open_form(self,actor=None,version=None):
        self.client.force_login(actor or self.actor)
        self.patch=patch.object(ui,'storage',return_value=self.storage);self.patch.start();self.addCleanup(self.patch.stop)
        self.version=version or self.base
        self.url=reverse('workbench:authority_review',args=[self.version.id])
        response=self.client.get(self.url)
        self.assertEqual(response.status_code,200)
        self.data=copy.deepcopy(response.context['form'])
        return response

    def fill(self,operation='candidate'):
        for field,value in self.values.items():
            self.data.update({field+'_value':value,field+'_evidence_id':str(self.proofs[0].id),field+'_reason':'合成正文已核对'})
        self.data.update(operation=operation,reason='合成网页验收',issue_signature_question_reason='合成签署已核对',issue_signature_question_proof=str(self.proofs[0].id))

    def counts(self):return (ContractVersion.objects.count(),AuditEvent.objects.count(),PricePublication.objects.count())

    def test_anonymous_redirect(self):
        self.assertEqual(self.client.get(reverse('workbench:authorities')).status_code,302)

    def test_reader_sees_unknown_and_no_write_controls(self):
        self.client.force_login(self.reader)
        response=self.client.get(reverse('workbench:authority_detail',args=[self.base.id]))
        self.assertContains(response,'未知');self.assertNotContains(response,'复核并保存新版本')
        self.assertEqual(self.client.get(reverse('workbench:authority_review',args=[self.base.id])).status_code,404)

    def test_reader_post_cannot_write(self):
        self.open_form();self.fill();self.client.force_login(self.reader);before=self.counts()
        self.assertEqual(self.client.post(self.url,self.data).status_code,404);self.assertEqual(before,self.counts())

    def test_candidate_saves_new_version_no_price(self):
        self.open_form();self.fill();self.data['validity_to_value']=''
        self.assertEqual(self.client.post(self.url,self.data).status_code,302)
        v=ContractVersion.objects.latest('version');self.assertFalse(v.applicability_confirmed)
        self.assertIsNone(v.snapshot['content']['request']['observations']['validity_to']['value']);self.assertEqual(PricePublication.objects.count(),0)

    def test_identity_keeps_missing_dates_unknown(self):
        self.open_form();self.fill('identity')
        for f in ['validity_from','validity_to']:self.data[f+'_value']=''
        self.assertEqual(self.client.post(self.url,self.data).status_code,302)
        v=ContractVersion.objects.latest('version');self.assertFalse(v.applicability_confirmed);self.assertIsNone(v.validity_from)

    def test_complete_applicability_saves_exact_binding(self):
        self.open_form();self.fill('applicability');response=self.client.post(self.url,self.data)
        self.assertEqual(response.status_code,302);v=ContractVersion.objects.latest('version')
        self.assertTrue(v.applicability_confirmed);self.assertEqual(v.version,2)
        self.assertEqual(v.snapshot['content']['request']['sources'][0]['expected_revision_id'],None)

    def test_missing_scope_failure_preserves_all_input_and_no_write(self):
        self.open_form();self.fill('applicability');self.data['scope_value']='';before=self.counts()
        response=self.client.post(self.url,self.data)
        self.assertEqual(response.status_code,400);self.assertContains(response,'适用范围缺少原文观察',status_code=400)
        self.assertEqual(response.context['form'],self.data);self.assertEqual(before,self.counts())

    def test_stale_form_rejected_with_input_preserved(self):
        self.open_form();self.fill();original=copy.deepcopy(self.data)
        self.assertEqual(self.client.post(self.url,self.data).status_code,302)
        original['reason']='陈旧页面的未保存说明';base=signing.loads(original['baseline'],salt=ui.SALT);base['key']=str(uuid.uuid4());original['baseline']=signing.dumps(base,salt=ui.SALT,compress=True)
        before=self.counts();response=self.client.post(self.url,original)
        self.assertEqual(response.status_code,409);self.assertContains(response,'陈旧页面的未保存说明',status_code=409);self.assertEqual(before,self.counts())

    def test_same_submission_replay_does_not_duplicate(self):
        self.open_form();self.fill();self.client.post(self.url,self.data);before=self.counts()
        self.assertEqual(self.client.post(self.url,self.data).status_code,302);self.assertEqual(before,self.counts())

    def test_modified_same_key_rejected(self):
        self.open_form();self.fill();self.client.post(self.url,self.data);self.data['reason']='changed'
        self.assertEqual(self.client.post(self.url,self.data).status_code,409)

    def test_forged_baseline_rejected(self):
        self.open_form();self.fill();self.data['baseline']+='X';before=self.counts()
        self.assertEqual(self.client.post(self.url,self.data).status_code,400);self.assertEqual(before,self.counts())

    def test_wrong_version_baseline_rejected(self):
        self.open_form();self.fill();b=signing.loads(self.data['baseline'],salt=ui.SALT);b['version_id']=str(uuid.uuid4())
        self.data['baseline']=signing.dumps(b,salt=ui.SALT)
        self.assertEqual(self.client.post(self.url,self.data).status_code,400)

    def test_foreign_proof_not_blessed(self):
        self.open_form();self.fill();self.data['scope_evidence_id']=str(self.proofs[1].id)
        self.assertEqual(self.client.post(self.url,self.data).status_code,400)

    def test_changed_proof_manifest_rejected(self):
        self.open_form();self.fill();Evidence.objects.filter(pk=self.proofs[0].id).update(raw_text='altered')
        self.assertEqual(self.client.post(self.url,self.data).status_code,409)

    def test_grant_revoked_after_get_hides_context(self):
        self.open_form();self.fill();SourceGrant.objects.filter(user=self.actor,occurrence=self.proofs[0].occurrence).update(revoked_at=timezone.now())
        response=self.client.post(self.url,self.data);self.assertEqual(response.status_code,404);self.assertNotContains(response,'合成合同',status_code=404)

    def test_review_grant_removed_after_get_rejected(self):
        self.open_form();self.fill();SourceGrant.objects.filter(user=self.actor).update(can_review=False)
        self.assertEqual(self.client.post(self.url,self.data).status_code,404)

    def test_permission_removed_after_get_rejected(self):
        self.open_form();self.fill();self.actor.user_permissions.remove(Permission.objects.get(codename='propose_contract_authority'))
        self.assertEqual(self.client.post(self.url,self.data).status_code,404)

    def test_binding_permission_removed_after_get_rejected(self):
        self.open_form();self.fill('identity');self.actor.user_permissions.remove(Permission.objects.get(codename='confirm_catalog_link'))
        self.assertEqual(self.client.post(self.url,self.data).status_code,404)

    def test_xss_values_escaped_on_failure(self):
        self.open_form();self.fill('applicability');self.data['scope_value']='';self.data['reason']='<script>alert(1)</script>'
        response=self.client.post(self.url,self.data);self.assertContains(response,'&lt;script&gt;',status_code=400);self.assertNotContains(response,'<script>',status_code=400)

    def test_csrf_required(self):
        self.open_form();self.fill();self.client.handler.enforce_csrf_checks=True
        self.assertEqual(self.client.post(self.url,self.data).status_code,403)

    def test_identity_and_applicability_buttons_separate(self):
        response=self.open_form();self.assertContains(response,'确认身份');self.assertContains(response,'确认适用性');self.assertContains(response,'保存待核候选')

    def test_partial_multi_source_grant_hides_whole_version(self):
        v=save_authority(actor=self.actor,cluster_id=self.cluster.id,payload=self.payload('applicability',two=True),storage=self.storage)
        SourceGrant.objects.filter(user=self.reader,occurrence=self.proofs[1].occurrence).update(revoked_at=timezone.now())
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(reverse('workbench:authority_detail',args=[v.id])).status_code,404)

    def test_selected_extra_source_has_explicit_proof(self):
        from backend.catalog.linking import change_links
        change_links(actor=self.actor,operation='relink',reason='synthetic',idempotency_key=uuid.uuid4(),entries=[{'occurrence_id':str(self.proofs[1].occurrence_id),'expected_revision_id':None,'cluster_id':str(self.cluster.id),'contract_id':str(self.base.id),'relation_kind':'quote_attachment','state':'candidate','reasoning':{'blockers':[]},'evidence_ids':[str(self.proofs[1].id)]}])
        self.open_form();self.fill('applicability');self.data['proof_'+str(self.proofs[1].id)]='on'
        self.assertEqual(self.client.post(self.url,self.data).status_code,302)
        self.assertEqual(len(ContractVersion.objects.latest('version').snapshot['content']['request']['sources']),2)

    def test_corrupt_snapshot_controlled_error(self):
        v=save_authority(actor=self.actor,cluster_id=self.cluster.id,payload=self.payload(),storage=self.storage)
        broken=copy.deepcopy(v.snapshot);broken['sha256']='0'*64;ContractVersion.objects.filter(pk=v.id).update(snapshot=broken)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(reverse('workbench:authority_detail',args=[v.id])).status_code,503)

    def test_method_not_allowed(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(reverse('workbench:authorities')).status_code,405)

    def test_unknown_raw_mode_preserved_as_candidate(self):
        self.open_form();self.fill();self.data.update(pricing_mode_value='__raw__',pricing_mode_raw_value='合成未归类原文口径')
        self.assertEqual(self.client.post(self.url,self.data).status_code,302)
        self.assertEqual(ContractVersion.objects.latest('version').snapshot['content']['request']['observations']['pricing_mode']['value'],'合成未归类原文口径')

    def test_raw_mode_cannot_become_applicable(self):
        self.open_form();self.fill('applicability');self.data.update(pricing_mode_value='__raw__',pricing_mode_raw_value='不明确口径')
        self.assertEqual(self.client.post(self.url,self.data).status_code,400)

    def test_historical_proof_mismatch_cannot_be_presented_as_original(self):
        v=save_authority(actor=self.actor,cluster_id=self.cluster.id,payload=self.payload(),storage=self.storage)
        Evidence.objects.filter(pk=self.proofs[0].id).update(raw_text='changed after snapshot')
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(reverse('workbench:authority_detail',args=[v.id])).status_code,400)

    def test_review_only_permission_without_source_grants_cannot_edit(self):
        self.actor.user_permissions.remove(Permission.objects.get(codename='propose_contract_authority'))
        SourceGrant.objects.filter(user=self.actor).update(can_review=False)
        self.client.force_login(self.actor)
        self.assertEqual(self.client.get(reverse('workbench:authority_review',args=[self.base.id])).status_code,404)

    def test_retracted_source_rejects_old_form(self):
        from backend.catalog.linking import change_links, current_link
        change_links(actor=self.actor,operation='relink',reason='fixture',idempotency_key=uuid.uuid4(),entries=[{'occurrence_id':str(self.proofs[0].occurrence_id),'expected_revision_id':None,'cluster_id':str(self.cluster.id),'contract_id':str(self.base.id),'relation_kind':'contract_text','state':'candidate','reasoning':{'blockers':[]},'evidence_ids':[str(self.proofs[0].id)]}])
        self.open_form();self.fill('applicability');head=current_link(self.proofs[0].occurrence_id)
        change_links(actor=self.actor,operation='retract',reason='撤回合成归属',idempotency_key=uuid.uuid4(),entries=[{'occurrence_id':str(self.proofs[0].occurrence_id),'expected_revision_id':str(head.id),'cluster_id':str(self.cluster.id),'contract_id':str(self.base.id),'relation_kind':'contract_text','state':'retracted','reasoning':{'blockers':[]},'evidence_ids':[str(self.proofs[0].id)]}])
        before=self.counts();self.assertEqual(self.client.post(self.url,self.data).status_code,409);self.assertEqual(before,self.counts())

    def test_form_baseline_is_bound_to_actor(self):
        self.open_form();self.fill();b=signing.loads(self.data['baseline'],salt=ui.SALT);b['actor_id']=str(uuid.uuid4())
        self.data['baseline']=signing.dumps(b,salt=ui.SALT)
        self.assertEqual(self.client.post(self.url,self.data).status_code,400)

    def test_snapshot_history_includes_actor_reason_and_utc(self):
        self.open_form();self.fill();response=self.client.post(self.url,self.data,follow=True)
        self.assertContains(response,'合成网页验收');self.assertContains(response,'authority-fixture');self.assertContains(response,'UTC')

    def test_overlong_field_rejected_without_partial_write(self):
        self.open_form();self.fill();self.data['scope_value']='x'*5001;before=self.counts()
        self.assertEqual(self.client.post(self.url,self.data).status_code,400);self.assertEqual(before,self.counts())

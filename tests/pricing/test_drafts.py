"""Raw revision/edit boundaries. Synthetic sources and memory database only."""
import copy
import json
import uuid
from unittest.mock import patch
from django.contrib.auth.models import User,Permission
from django.test import TestCase,Client
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.utils import timezone
from backend.core.models import PriceDraftRevision,PriceLine,PriceRevision,PricePublication,ReviewDecision,AuditEvent,SourceGrant,Evidence
from backend.core.validation import canonical_digest
from backend.pricing.drafts import save_draft,initial_snapshot
from backend.ingestion.storage import IngestionError
from backend.pricing.package import write_package
from tests.pricing import test_mapping

class DraftTests(TestCase):
    build=test_mapping.MappingTests.build
    def setUp(self):
        test_mapping.MappingTests.setUp(self)
        self.actor.user_permissions.add(Permission.objects.get(codename='add_pricedraftrevision',content_type__app_label='core'))
        self.cid='FIXN-BOQ-r8';self.packet=self.package['records'][0]
    def payload(self,packet=None,**changes):
        packet=packet or self.packet;field=next(f for f in packet['fields'] if f['key']=='unit_price_raw')
        data={'base_sha256':canonical_digest(packet),'expected_revision_id':None,'idempotency_key':str(uuid.uuid4()),
            'operation':'value','field':'unit_price_raw','value':'134.63999999999999','reason':'合成数字词元核对，仍待审核',
            'evidence_id':field['evidence_id'],'locator':copy.deepcopy(field['locator'])}
        data.update(changes);return data
    def save(self,**changes):return save_draft(self.actor,self.cid,self.payload(**changes))
    def fail(self,code,payload=None,actor=None,cid=None):
        before=(PriceDraftRevision.objects.count(),AuditEvent.objects.count())
        with self.assertRaises(IngestionError) as error:save_draft(actor or self.actor,cid or self.cid,payload or self.payload())
        self.assertEqual(error.exception.code,code);self.assertEqual(before,(PriceDraftRevision.objects.count(),AuditEvent.objects.count()))
    def test_first_long_token_and_unknowns_lossless(self):
        draft=self.save();self.assertEqual(draft.revision,1)
        self.assertEqual(draft.snapshot['fields']['unit_price_raw']['value'],'134.63999999999999')
        self.assertEqual(draft.snapshot['origin'],self.packet)
        self.assertIsNone(draft.snapshot['fields']['currency']['value']);self.assertIsNone(draft.snapshot['fields']['tax_basis']['value'])
        self.assertFalse(draft.snapshot['publishable']);self.assertEqual(draft.snapshot['fields']['unit_price_raw']['state'],'pending')
        self.assertEqual(AuditEvent.objects.filter(operation='price.draft.value').count(),1)
        for model in [PriceLine,PriceRevision,ReviewDecision,PricePublication]:self.assertEqual(model.objects.count(),0)
    def test_two_edits_preserve_previous_and_provenance(self):
        first=self.save();second=self.save(value='134.65',expected_revision_id=str(first.id),reason='合成第二次修改')
        self.assertEqual(second.supersedes_id,first.id);self.assertEqual(second.revision,2)
        first.refresh_from_db();self.assertEqual(first.snapshot['fields']['unit_price_raw']['value'],'134.63999999999999')
        self.assertEqual(second.snapshot['fields']['unit_price_raw']['locator']['cell_range'],'G8')
    def test_all_thirteen_fields_preserved_and_context_remains_pending(self):
        draft=self.save(field='tax_basis',value='含税口径候选',locator=self.packet['row_locator'])
        self.assertEqual(len(draft.snapshot['fields']),13);self.assertEqual(draft.snapshot['fields']['tax_basis']['state'],'pending')
    def test_model_update_and_delete_rejected(self):
        draft=self.save();draft.snapshot['fields']['unit_price_raw']['value']='999'
        with self.assertRaises(ValidationError):draft.save()
        with self.assertRaises(ValidationError):draft.delete()
        draft.refresh_from_db();draft.created_at=timezone.now()
        with self.assertRaises(ValidationError):draft.save()
    def test_model_fingerprint_approval_and_origin_rejected(self):
        draft=self.save()
        for mutate in [lambda s:s.update(publishable=True),lambda s:s['fields']['unit_price_raw'].update(state='confirmed'),lambda s:s['origin'].update(id='another'),lambda s:s['fields']['unit_price_raw'].update(evidence_id='not-a-uuid')]:
            snapshot=copy.deepcopy(draft.snapshot);mutate(snapshot)
            draft.snapshot=snapshot;draft.snapshot_sha256=canonical_digest(snapshot)
            with self.assertRaises(ValidationError):draft.clean()
    def test_replay_same_content_adds_once_even_after_later_revision(self):
        payload=self.payload();first=save_draft(self.actor,self.cid,payload)
        self.save(value='134.65',expected_revision_id=str(first.id))
        replay=save_draft(self.actor,self.cid,payload);self.assertEqual(first.id,replay.id)
        self.assertEqual(PriceDraftRevision.objects.count(),2);self.assertEqual(AuditEvent.objects.filter(operation__startswith='price.draft.').count(),2)
    def test_same_key_different_content_conflict(self):
        payload=self.payload();save_draft(self.actor,self.cid,payload);payload['value']='134.65';self.fail('draft_idempotency_conflict',payload)
    def test_stale_first_and_stale_successor_rejected(self):
        first=self.save();self.fail('draft_stale_revision')
        self.save(value='134.65',expected_revision_id=str(first.id));self.fail('draft_stale_revision',self.payload(value='134.66',expected_revision_id=str(first.id)))
    def test_invalid_values_never_save(self):
        for value in [1.2,True,'NaN','Infinity','1e2','1e9999','1,000',' 1 ','1'*121]:self.fail('draft_invalid_value',self.payload(value=value))
    def test_unknown_empty_zero_negative_distinct(self):
        previous=None
        for value,state in [(None,'unknown'),('','pending'),('0','pending'),('-2','pending')]:
            draft=self.save(value=value,expected_revision_id=str(previous.id) if previous else None)
            self.assertEqual(draft.snapshot['fields']['unit_price_raw']['value'],value);self.assertEqual(draft.snapshot['fields']['unit_price_raw']['state'],state);previous=draft
    def test_wrong_field_locator_and_cross_source_evidence_rejected(self):
        bad=copy.deepcopy(self.payload());bad['locator']['cell_range']='F8';self.fail('draft_field_evidence_required',bad)
        self.fail('draft_field_evidence_required',self.payload(evidence_id=str(self.registrations['FIXS'].id)))
    def test_file_and_rejected_parser_cannot_be_field_evidence(self):
        self.fail('draft_field_evidence_required',self.payload(evidence_id=str(self.registrations['FIXN'].id),locator={'kind':'file'}))
    def test_issue_note_scan_without_specific_proof(self):
        packet=self.package['records'][2]
        payload=self.payload(packet,operation='issue',value=None,evidence_id=None,locator={},reason='合成扫描价格缺证，不补零')
        draft=save_draft(self.actor,packet['id'],payload)
        self.assertIsNone(draft.snapshot['fields']['unit_price_raw']['value']);self.assertEqual(len(draft.snapshot['notes']),1)
    def test_scan_without_field_evidence_cannot_change_value(self):
        packet=self.package['records'][2]
        self.fail('draft_field_evidence_required',self.payload(packet,value='10',evidence_id=str(self.registrations['FIXS'].id)),cid=packet['id'])
    def test_noop_reason_and_unknown_field_rejected(self):
        self.fail('draft_no_change',self.payload(value='134.64'))
        self.fail('draft_invalid_request',self.payload(reason=' '));self.fail('draft_invalid_request',self.payload(field='approve_price'))
        self.fail('draft_invalid_request',{**self.payload(),'approved':True})
    def test_permission_missing_review_grant_or_anchor_revocation(self):
        self.actor.user_permissions.remove(Permission.objects.get(codename='add_pricedraftrevision',content_type__app_label='core'))
        self.fail('draft_unavailable');self.actor.user_permissions.add(Permission.objects.get(codename='add_pricedraftrevision',content_type__app_label='core'))
        SourceGrant.objects.filter(user=self.actor,occurrence=self.sources['FIXN']).update(can_review=False);self.fail('draft_unavailable')
        SourceGrant.objects.filter(user=self.actor,occurrence=self.sources['FIXA']).update(revoked_at=timezone.now());self.fail('price_candidate_unavailable')
    def test_disabled_account_and_superuser_without_source_grant(self):
        admin=User.objects.create_superuser('draft-no-sources',password='synthetic-only')
        self.fail('price_candidate_unavailable',actor=admin)
        User.objects.filter(pk=self.actor.pk).update(is_active=False);self.fail('price_candidate_unavailable')
    def test_bad_mapping_fingerprint_rejected(self):self.fail('draft_context_changed',self.payload(base_sha256='0'*64))
    def test_changed_mapping_preserves_old_draft_and_blocks_new(self):
        self.save();package=copy.deepcopy(self.package);package['records'][0]['gaps'].append('new_pending_issue');write_package(self.package_root,package)
        self.fail('draft_context_changed',self.payload(packet=package['records'][0],expected_revision_id=str(PriceDraftRevision.objects.get().id),value='134.65'))
    def test_corrupt_source_and_draft_are_blocked(self):
        draft=self.save();snapshot=copy.deepcopy(draft.snapshot);snapshot['fields']['unit_price_raw']['value']='999'
        PriceDraftRevision.objects.filter(pk=draft.pk).update(snapshot=snapshot)
        self.fail('draft_corrupt',self.payload(expected_revision_id=str(draft.id),value='134.65'))
        self.assertEqual(self.client.get('/price-candidates/'+self.cid+'/history/').status_code,503)
    def test_audit_failure_rolls_back_whole_revision(self):
        with patch('backend.pricing.drafts.AuditEvent.objects.create',side_effect=OperationalError('synthetic busy')):self.fail('draft_busy')
    def test_http_edit_history_and_escaped_reason(self):
        response=self.client.get('/price-candidates/'+self.cid+'/edit/');self.assertContains(response,'保存候选修订')
        response=self.client.post('/price-candidates/'+self.cid+'/edit/',json.dumps(self.payload(reason='<script>synthetic</script>')),content_type='application/json')
        self.assertEqual(response.status_code,200);self.assertFalse(response.json()['publishable'])
        response=self.client.get('/price-candidates/'+self.cid+'/history/');self.assertContains(response,'134.63999999999999');self.assertContains(response,'&lt;script&gt;');self.assertNotContains(response,'<script>synthetic')
    def test_http_form_stale_preserves_inputs_and_refresh_link(self):
        self.save();p=self.payload(value='134.66',reason='keep unsaved reason')
        form={**p,'expected_revision_id':'','locator':json.dumps(p['locator']),'value_state':'text'}
        response=self.client.post('/price-candidates/'+self.cid+'/edit/',form)
        self.assertEqual(response.status_code,409);self.assertContains(response,'134.66',status_code=409);self.assertContains(response,'keep unsaved reason',status_code=409)
        self.assertEqual(PriceDraftRevision.objects.count(),1)
    def test_http_readonly_sees_history_but_cannot_edit(self):
        self.save();self.actor.user_permissions.clear();self.client.force_login(User.objects.get(pk=self.actor.pk))
        self.assertEqual(self.client.get('/price-candidates/'+self.cid+'/history/').status_code,200)
        self.assertEqual(self.client.get('/price-candidates/'+self.cid+'/edit/').status_code,404)
        response=self.client.post('/price-candidates/'+self.cid+'/edit/',json.dumps(self.payload()),content_type='application/json');self.assertEqual(response.status_code,404)
    def test_csrf_required_for_actual_form(self):
        client=Client(enforce_csrf_checks=True);client.force_login(self.actor)
        self.assertEqual(client.post('/price-candidates/'+self.cid+'/edit/',{'field':'unit_price_raw'}).status_code,403)
    def test_history_permission_rechecked(self):
        self.save();SourceGrant.objects.filter(user=self.actor,occurrence=self.sources['FIXA']).update(revoked_at=timezone.now())
        self.assertEqual(self.client.get('/price-candidates/'+self.cid+'/history/').status_code,404)
    def test_get_does_not_create_draft_and_invalid_method_rejected(self):
        self.client.get('/price-candidates/'+self.cid+'/edit/');self.client.get('/price-candidates/'+self.cid+'/history/')
        self.assertEqual(PriceDraftRevision.objects.count(),0)
        self.assertEqual(self.client.delete('/price-candidates/'+self.cid+'/edit/').status_code,405)

    def test_source_corruption_blocks_save_and_history(self):
        self.save();asset=self.sources['FIXN'].asset
        (self.root/'evidence'/asset.storage_key).write_bytes(b'corrupt synthetic file')
        with self.assertRaises(IngestionError):self.save(value='134.65',expected_revision_id=str(PriceDraftRevision.objects.get().id))
        self.assertEqual(PriceDraftRevision.objects.count(),1)
        self.assertEqual(self.client.get('/price-candidates/'+self.cid+'/history/').status_code,503)

    def test_actor_scoped_idempotency_does_not_collide_in_audit(self):
        key=str(uuid.uuid4());first=self.save(idempotency_key=key)
        other=User.objects.create_user('another-draft-reviewer',password='synthetic-only')
        other.user_permissions.add(Permission.objects.get(codename='add_pricedraftrevision',content_type__app_label='core'))
        for source in self.sources.values():SourceGrant.objects.create(user=other,occurrence=source,can_review=True)
        second=save_draft(other,self.cid,self.payload(idempotency_key=key,expected_revision_id=str(first.id),value='134.65'))
        self.assertNotEqual(first.actor_id,second.actor_id)
        self.assertEqual(AuditEvent.objects.filter(operation='price.draft.value').count(),2)

    def test_rejected_parser_risk_proof_cannot_support_edit(self):
        source=self.sources['FIXS']
        proof=Evidence.objects.create(occurrence=source,key='T08:FIXS-3.84',locator_raw='synthetic p1 rejected risk row',locator={'kind':'pdf','page':1},
            extraction_method='local_ocr_candidate',extraction_version='T07-native-v1')
        package=self.build();write_package(self.package_root,package);packet=package['records'][2]
        self.fail('draft_field_evidence_required',self.payload(packet,value='10',evidence_id=str(proof.id),locator=proof.locator),cid=packet['id'])

"""B3.2 actual controlled synthetic DOCX inputs; isolated database and temp files."""
import copy
import hashlib
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User,Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from backend.core.models import (CaseCluster,ContractVersion,SourceOccurrence,Evidence,SourceGrant,
    AuditEvent,CatalogChange,DocumentLinkRevision,ExtractionSnapshot,PricePublication,PriceDraftRevision)
from backend.core.validation import canonical_digest
from backend.catalog.authority import save_authority,proof_manifest,history
from backend.catalog.authority_schema import FIELDS,confirmation_blockers,normalize_request,SCHEMA
from backend.catalog.linking import current_link,change_links
from backend.ingestion.registry import import_batch
from backend.ingestion.parsers.service import parse_occurrence
from backend.ingestion.storage import LocalStorage,IngestionError
from tests.parsers.test_parsers import zip_bytes


class AuthorityServiceTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.original=self.root/'original';self.original.mkdir()
        self.storage=LocalStorage(self.root/'controlled')
        self.actor=User.objects.create_user('authority-fixture')
        self.actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=[
            'propose_contract_authority','confirm_contract_authority','add_sourceasset','add_extractionsnapshot',
            'add_catalogchange','confirm_catalog_link']))
        self.reader=User.objects.create_user('read-fixture')
        self.values={'identity':'合成合同','business_number':'SYN-ONLY','execution_basis':'合成双方签署观察',
            'scope':'合成机房修复','pricing_mode':'unit_rate','validity_from':'2026-01-01',
            'validity_to':'2026-12-31','tax_basis':'included','supply_mode':'contractor_supplied'}
        self.proofs=[]
        for n,content in enumerate(['合成资料仅用于工程验收。'+str(self.values),'合成补充材料，未说明有效期。']):
            raw=zip_bytes({'[Content_Types].xml':'<Types/>','word/document.xml':
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'+content+'</w:t></w:r></w:p></w:body></w:document>'})
            name=f'synthetic-{n}.docx';(self.original/name).write_bytes(raw)
            import_batch(records=[{'id':f'AUTH-{n}','path':name,'sha256':hashlib.sha256(raw).hexdigest(),
                'bytes':len(raw),'extension':'.docx'}],namespace='B3.2-test-only',idempotency_key=uuid.uuid4(),
                actor=self.actor,source_root=self.original,storage=self.storage)
            source=SourceOccurrence.objects.get(registry_id=f'AUTH-{n}')
            parse_occurrence(source.id,actor=self.actor,storage=self.storage)
            proof=Evidence.objects.get(occurrence=source,extraction_method='source_preserving_parser');self.proofs.append(proof)
            SourceGrant.objects.create(user=self.actor,occurrence=source,can_review=True)
            SourceGrant.objects.create(user=self.reader,occurrence=source)
        self.cluster=CaseCluster.objects.create(key='B3.2-synthetic',name='合成合同候选',kind='project')
        self.base=ContractVersion.objects.create(cluster=self.cluster,version=1,name='合成初始候选',
            primary_evidence=self.proofs[0],snapshot={'blockers':['signature_question'],'fixture_only':True})

    def payload(self,operation='candidate',version=None,two=False,unknown=False):
        proofs=self.proofs if two else self.proofs[:1]
        sources=[]
        for proof in proofs:
            head=current_link(proof.occurrence_id)
            sources.append({'occurrence_id':str(proof.occurrence_id),'expected_revision_id':str(head.id) if head else None,
                'evidence_ids':[str(proof.id)],'evidence_sha256':{str(proof.id):canonical_digest(proof_manifest(proof))},
                'relation_kind':'contract_text' if proof==self.proofs[0] else 'quote_attachment','resolutions':{}})
        observations={f:{'value':self.values[f],'evidence_id':str(self.proofs[0].id),'reason':'合成具体正文观察，未用于业务'} for f in FIELDS}
        if unknown:
            for f in ['validity_from','validity_to']:observations[f]={'value':None,'evidence_id':None,'reason':None}
        return {'expected_version_id':str((version or self.base).id),'operation':operation,'primary_evidence_id':str(self.proofs[0].id),
            'observations':observations,'sources':sources,'unresolved':['signature_question'],
            'resolutions':{} if operation=='candidate' else {'signature_question':{'reason':'合成签署观察已人工说明','evidence_id':str(self.proofs[0].id)}},
            'reason':'合成服务验收，不批准任何价格','idempotency_key':str(uuid.uuid4())}

    def save(self,payload=None,actor=None):
        return save_authority(actor=actor or self.actor,cluster_id=self.cluster.id,payload=payload or self.payload(),storage=self.storage)

    def reject(self,code,payload,actor=None):
        before=(ContractVersion.objects.count(),CatalogChange.objects.count(),DocumentLinkRevision.objects.count(),AuditEvent.objects.count())
        with self.assertRaises(IngestionError) as caught:self.save(payload,actor)
        self.assertEqual(caught.exception.code,code)
        self.assertEqual(before,(ContractVersion.objects.count(),CatalogChange.objects.count(),DocumentLinkRevision.objects.count(),AuditEvent.objects.count()))

    def test_missing_dates_candidate_is_saved_without_binding_or_applicability(self):
        value=self.save(self.payload(unknown=True))
        self.assertEqual(value.supersedes,self.base);self.assertEqual(value.authority_state,'candidate')
        self.assertFalse(value.applicability_confirmed);self.assertIsNone(value.validity_from)
        self.assertIsNone(current_link(self.proofs[0].occurrence_id))
        self.assertEqual(value.snapshot['content']['remaining_issues'],['signature_question'])
        self.assertEqual(PricePublication.objects.count(),0)

    def test_identity_confirmation_does_not_imply_applicability(self):
        value=self.save(self.payload('identity',unknown=True))
        self.assertEqual(value.authority_state,'confirmed');self.assertFalse(value.applicability_confirmed)
        self.assertIsNone(value.validity_from);self.assertEqual(current_link(self.proofs[0].occurrence_id).contract_id,value.id)

    def test_complete_confirmation_atomically_binds_two_explicit_sources(self):
        value=self.save(self.payload('applicability',two=True))
        self.assertTrue(value.applicability_confirmed);self.assertEqual(str(value.validity_from),'2026-01-01')
        for proof in self.proofs:
            head=current_link(proof.occurrence_id);self.assertEqual(head.contract_id,value.id);self.assertEqual(head.state,'confirmed')
        self.assertEqual(CatalogChange.objects.count(),1)
        self.assertEqual(AuditEvent.objects.filter(operation__startswith='contract.authority.').count(),1)
        self.assertEqual(PriceDraftRevision.objects.count(),0);self.assertEqual(PricePublication.objects.count(),0)

    def test_candidate_then_confirmation_preserves_old_snapshot(self):
        candidate=self.save();original=copy.deepcopy(candidate.snapshot)
        confirmed=self.save(self.payload('applicability',candidate))
        candidate.refresh_from_db();self.assertEqual(candidate.snapshot,original)
        self.assertEqual(confirmed.supersedes_id,candidate.id);self.assertEqual(len(history(self.reader,self.cluster.id)),3)

    def test_same_submission_replayed_even_after_later_revision(self):
        payload=self.payload();first=self.save(payload)
        self.save(self.payload(version=first))
        self.assertEqual(self.save(payload).id,first.id)
        self.assertEqual(ContractVersion.objects.count(),3)

    def test_same_key_different_content_conflicts(self):
        payload=self.payload();self.save(payload);payload['reason']='Changed content'
        self.reject('authority_idempotency_conflict',payload)

    def test_confirm_replay_does_not_duplicate_version_binding_or_audit(self):
        payload=self.payload('applicability',two=True);version=self.save(payload)
        counts=(ContractVersion.objects.count(),CatalogChange.objects.count(),DocumentLinkRevision.objects.count(),AuditEvent.objects.count())
        self.assertEqual(self.save(payload).id,version.id)
        self.assertEqual(counts,(ContractVersion.objects.count(),CatalogChange.objects.count(),DocumentLinkRevision.objects.count(),AuditEvent.objects.count()))

    def test_confirmation_requires_explicit_catalog_binding_permissions(self):
        self.actor.user_permissions.remove(Permission.objects.get(codename='confirm_catalog_link'))
        self.reject('catalog_confirm_permission_required',self.payload('identity'))

    def test_identity_execution_cannot_be_confirmed_from_quote_attachment(self):
        payload=self.payload('identity',two=True)
        payload['observations']['execution_basis']['evidence_id']=str(self.proofs[1].id)
        self.reject('authority_identity_contract_text_required:execution_basis',payload)

    def test_all_required_applicability_fields_have_explicit_values(self):
        for field in ['scope','pricing_mode','tax_basis','supply_mode']:
            payload=self.payload('applicability');payload['observations'][field]={'value':None,'evidence_id':None,'reason':None}
            self.reject('authority_observation_required:'+field,payload)

    def test_unknown_or_unsupported_basis_cannot_be_marked_applicable(self):
        for field in ['pricing_mode','tax_basis','supply_mode']:
            payload=self.payload('applicability');payload['observations'][field]['value']='not_confirmed'
            self.reject('authority_unsupported_basis:'+field,payload)

    def test_corrupt_saved_snapshot_blocks_successor_and_replay(self):
        payload=self.payload();version=self.save(payload)
        ContractVersion.objects.filter(pk=version.id).update(snapshot={**version.snapshot,'sha256':'0'*64})
        self.reject('authority_snapshot_corrupt',self.payload(version=version))
        self.reject('authority_snapshot_corrupt',payload)

    def test_receipt_pointing_to_missing_version_rejected_without_new_writes(self):
        payload=self.payload();version=self.save(payload)
        AuditEvent.objects.filter(entity_id=version.id,operation='contract.authority.candidate').update(entity_id=uuid.uuid4())
        self.reject('authority_snapshot_corrupt',payload)

    def test_stale_contract_version_cannot_create_successor(self):
        payload=self.payload();self.save()
        self.reject('authority_stale_version',payload)

    def test_source_association_changed_after_form_rejected(self):
        payload=self.payload();proof=self.proofs[0]
        change_links(entries=[{'occurrence_id':str(proof.occurrence_id),'expected_revision_id':None,
            'cluster_id':str(self.cluster.id),'contract_id':str(self.base.id),'relation_kind':'contract_text','state':'candidate',
            'reasoning':{'fixture_only':True},'evidence_ids':[str(proof.id)]}],actor=self.actor,operation='relink',reason='Synthetic change',idempotency_key=uuid.uuid4())
        self.reject('authority_stale_association',payload)

    def test_previous_issue_cannot_be_dropped_on_confirmation(self):
        payload=self.payload('identity');payload['unresolved']=[];payload['resolutions']={}
        self.reject('authority_unresolved:signature_question',payload)

    def test_candidate_resolution_does_not_clear_issue_before_confirmation(self):
        payload=self.payload();payload['resolutions']={'signature_question':{'reason':'Proposed only','evidence_id':str(self.proofs[0].id)}}
        candidate=self.save(payload)
        self.assertEqual(candidate.snapshot['content']['remaining_issues'],['signature_question'])

    def test_confirmation_without_dates_rejected(self):
        self.reject('authority_observation_required:validity_from',self.payload('applicability',unknown=True))

    def test_invalid_date_pairs_rejected(self):
        for raw in ['2026-13-01','2027-01-01','2026-12-31T00:00','2026-2-1']:
            payload=self.payload('applicability');payload['observations']['validity_from']['value']=raw
            self.reject('authority_validity_pair_required',payload)

    def test_identity_needs_signed_execution_observation(self):
        payload=self.payload('identity');payload['observations']['execution_basis']={'value':None,'evidence_id':None,'reason':None}
        self.reject('authority_observation_required:execution_basis',payload)

    def test_readonly_account_cannot_save(self):
        self.reject('authority_unavailable',self.payload(),self.reader)

    def test_ordinary_link_permissions_do_not_grant_authority(self):
        self.actor.user_permissions.remove(*Permission.objects.filter(codename__in=['propose_contract_authority','confirm_contract_authority']))
        self.reject('authority_unavailable',self.payload('applicability'))

    def test_permission_cached_before_revocation_does_not_allow_save(self):
        self.assertTrue(self.actor.has_perm('core.propose_contract_authority'))
        self.actor.user_permissions.remove(Permission.objects.get(codename='propose_contract_authority'))
        self.reject('authority_unavailable',self.payload())

    def test_source_review_grant_required_even_for_superuser(self):
        User.objects.filter(pk=self.actor.id).update(is_superuser=True)
        SourceGrant.objects.filter(user=self.actor,occurrence=self.proofs[1].occurrence).update(can_review=False)
        self.reject('authority_unavailable',self.payload(two=True))

    def test_disabled_account_or_revoked_grant_blocks_replay(self):
        payload=self.payload();self.save(payload)
        SourceGrant.objects.filter(user=self.actor).update(revoked_at=timezone.now())
        self.reject('authority_unavailable',payload)

    def test_wrong_source_and_unselected_observation_proof_rejected(self):
        payload=self.payload();payload['sources'][0]['occurrence_id']=str(self.proofs[1].occurrence_id)
        self.reject('authority_unavailable',payload)
        payload=self.payload();payload['observations']['scope']['evidence_id']=str(self.proofs[1].id)
        self.reject('authority_invalid_request',payload)

    def test_whole_file_not_a_specific_candidate_proof(self):
        payload=self.payload();whole=Evidence.objects.get(occurrence=self.proofs[0].occurrence,extraction_method='registration_only')
        for field in payload['observations'].values():field['evidence_id']=str(whole.id)
        payload['primary_evidence_id']=str(whole.id)
        payload['sources'][0]['evidence_ids']=[str(whole.id)];payload['sources'][0]['evidence_sha256']={str(whole.id):canonical_digest(proof_manifest(whole))}
        self.reject('authority_specific_proof_required',payload)

    def test_changed_proof_fingerprint_and_corrupt_controlled_file_rejected(self):
        payload=self.payload();payload['sources'][0]['evidence_sha256'][str(self.proofs[0].id)]='0'*64
        self.reject('authority_proof_changed',payload)
        path=self.storage.root/self.proofs[0].occurrence.asset.storage_key;path.write_bytes(b'corrupt')
        self.reject('controlled_copy_corrupt',self.payload())

    def test_corrupt_extraction_snapshot_blocks_confirmation(self):
        payload=self.payload('applicability')
        ExtractionSnapshot.objects.filter(occurrence=self.proofs[0].occurrence).update(payload_sha256='0'*64)
        self.reject('authority_extraction_snapshot_invalid',payload)

    def test_partial_extraction_can_only_be_candidate(self):
        # A partial observation remains partial; no confirmation from auxiliary data.
        proof=Evidence.objects.create(occurrence=self.proofs[0].occurrence,key='partial-only',locator_raw='B1',
            locator={'kind':'body','block':'B1'},extraction_method='synthetic_partial',extraction_version='fixture-partial',
            raw_observation={'extraction_state':'partial'})
        self.proofs[0]=proof
        self.save(self.payload())
        self.reject('authority_incomplete_extraction',self.payload('identity',ContractVersion.objects.order_by('-version').first()))

    def test_final_authority_audit_failure_rolls_back_version_bindings_and_catalog_audit(self):
        original=AuditEvent.objects.create
        def fail(**kwargs):
            if kwargs['operation'].startswith('contract.authority.'):raise ValidationError('Synthetic audit failure')
            return original(**kwargs)
        with patch.object(AuditEvent.objects,'create',side_effect=fail):
            self.reject('authority_invalid_request',self.payload('applicability',two=True))

    def test_second_source_link_failure_rolls_back_first_source_and_version(self):
        original=DocumentLinkRevision.save
        def fail(instance,*args,**kwargs):
            if DocumentLinkRevision.objects.count():raise ValidationError('Synthetic second link failure')
            return original(instance,*args,**kwargs)
        with patch.object(DocumentLinkRevision,'save',fail):
            self.reject('authority_invalid_request',self.payload('applicability',two=True))

    def test_link_issue_needs_specific_explicit_resolution(self):
        proof=self.proofs[0]
        change_links(entries=[{'occurrence_id':str(proof.occurrence_id),'expected_revision_id':None,
            'cluster_id':str(self.cluster.id),'contract_id':str(self.base.id),'relation_kind':'contract_text','state':'candidate',
            'reasoning':{'blockers':['link_question']},'evidence_ids':[str(proof.id)]}],actor=self.actor,operation='relink',reason='Synthetic',idempotency_key=uuid.uuid4())
        payload=self.payload('identity');self.reject('catalog_unresolved:link_question',payload)
        payload['sources'][0]['resolutions']={'link_question':{'reason':'Synthetic source reviewed','evidence_id':str(proof.id)}}
        self.save(payload)

    def test_snapshot_and_time_cannot_be_overwritten(self):
        value=self.save();value.snapshot['content']['price_approved']=True
        with self.assertRaises(ValidationError):value.save()
        value.refresh_from_db();value.created_at=timezone.now()
        with self.assertRaises(ValidationError):value.save()
        with self.assertRaises(ValidationError):value.delete()

    def test_history_filters_each_sources_permission(self):
        self.save(self.payload(two=True));self.assertEqual(len(history(self.reader,self.cluster.id)),2)
        SourceGrant.objects.filter(user=self.reader,occurrence=self.proofs[1].occurrence).update(revoked_at=timezone.now())
        self.assertEqual(len(history(self.reader,self.cluster.id)),1)

    def test_schema_rejects_extra_approved_flag_duplicate_source_and_unknown_with_value(self):
        for mutate in [lambda p:p.update(approved=True),lambda p:p['sources'].append(copy.deepcopy(p['sources'][0])),
            lambda p:p['observations']['scope'].update(value=None)]:
            payload=self.payload();mutate(payload);self.reject('authority_invalid_request',payload)

    def test_only_explicit_selected_sources_are_rebound(self):
        value=self.save(self.payload('identity'))
        self.assertEqual(current_link(self.proofs[0].occurrence_id).contract_id,value.id)
        self.assertIsNone(current_link(self.proofs[1].occurrence_id))

    def test_identity_only_contract_is_not_publishable(self):
        from tests.workbench import test_authority
        from backend.core.models import publication_blockers
        # Reuse an independent memory-only price fixture, then unset applicability.
        fixture=test_authority.AuthorityTests();fixture.setUp()
        fixture.binding();ContractVersion.objects.filter(pk=fixture.contract.id).update(applicability_confirmed=False)
        self.assertIn('contract_applicability_not_confirmed',publication_blockers(fixture.price,fixture.approver))

"""B3.1 synthetic database guards. No real registry or persistent approvals."""
import hashlib
import tempfile
import uuid
from pathlib import Path

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from backend.catalog.linking import change_links, current_link
from backend.core.models import (SourceAsset, SourceOccurrence, Evidence, SourceGrant,
    ExtractionSnapshot, ContractVersion, PricePublication, publication_blockers)
from backend.core.validation import canonical_digest
from backend.ingestion.parsers.service import parse_occurrence
from backend.ingestion.registry import import_batch
from backend.ingestion.storage import LocalStorage
from tests.workbench import test_authority as fixtures
from tests.parsers.test_parsers import zip_bytes


class PublicationBindingTests(TestCase):
    # Reuse fixture functions without inheriting/discovering its six tests twice.
    setUp = fixtures.AuthorityTests.setUp
    publication = fixtures.AuthorityTests.publication
    binding = fixtures.AuthorityTests.binding

    def proof_for_source(self, *, cluster=None, observation=None, method='synthetic_full_fixture',
                         version='fixture-v1', locator=None):
        token = uuid.uuid4().hex
        sha = hashlib.sha256(token.encode()).hexdigest()
        asset = SourceAsset.objects.create(sha256=sha, size_bytes=1, extension='.pdf',
            verified_sha256=sha, storage_key=LocalStorage.key(sha))
        source = SourceOccurrence.objects.create(asset=asset, cluster=cluster,
            registry_namespace='B3.1-only-synthetic', registry_id=token, original_path='fixture.pdf')
        proof = Evidence.objects.create(occurrence=source, key='specific', locator_raw='Synthetic only',
            locator=locator or {'kind':'pdf','page':1}, extraction_method=method, extraction_version=version,
            raw_observation=observation if observation is not None else {'extraction_state':'parsed'})
        for person in self.people:
            SourceGrant.objects.create(user=person, occurrence=source, can_review=True)
        return proof

    def bind_proof(self, proof, *, state='confirmed', contract=None):
        contract = contract or self.contract
        head = current_link(proof.occurrence_id)
        entry = {'occurrence_id':str(proof.occurrence_id),
            'expected_revision_id':str(head.id) if head else None,
            'cluster_id':str(contract.cluster_id), 'contract_id':str(contract.id),
            'state':state, 'relation_kind':'contract_text', 'reasoning':{'fixture_only':True},
            'evidence_ids':[str(proof.id)]}
        return change_links(entries=[entry], actor=self.actor,
            operation='confirm' if state=='confirmed' else ('retract' if state=='retracted' else 'relink'),
            reason='Synthetic only', idempotency_key=uuid.uuid4())

    def blocked(self, code, publication=None):
        with self.assertRaises(ValidationError) as caught:
            (publication or self.publication()).save()
        self.assertIn(code, str(caught.exception))
        self.assertEqual(PricePublication.objects.count(), 0)

    def test_matching_legacy_cluster_without_current_binding_cannot_publish(self):
        # Simulate an old registered row; no public API mutates source snapshots.
        SourceOccurrence.objects.filter(pk=self.source.id).update(cluster=self.contract.cluster)
        self.blocked('authority_source_link_required')
        self.assertIn('field_evidence_source_link_required:price',publication_blockers(self.price,self.approver))
        self.assertIn('price_source_link_required',publication_blockers(self.price,self.approver))

    def test_exact_current_binding_overrides_irrelevant_legacy_cluster(self):
        from backend.core.models import CaseCluster
        other = CaseCluster.objects.create(key='old-unrelated',name='Synthetic old context',kind='project')
        SourceOccurrence.objects.filter(pk=self.source.id).update(cluster=other)
        self.binding()
        self.assertEqual(publication_blockers(self.price,self.approver), [])
        self.publication().save()
        self.assertEqual(PricePublication.objects.count(),1)

    def test_retracted_binding_cannot_reuse_previous_confirmed_revision(self):
        self.binding(); self.bind_proof(self.proof,state='retracted')
        self.blocked('authority_source_link_unconfirmed')

    def test_rebinding_same_cluster_different_version_invalidates_old_price(self):
        self.binding()
        other=ContractVersion.objects.create(cluster=self.contract.cluster,version=2,
            name='Synthetic different revision',primary_evidence=self.proof,authority_state='confirmed')
        self.bind_proof(self.proof,contract=other)
        self.blocked('price_evidence_wrong_contract_version')

    def test_price_primary_source_separate_from_confirmed_fields_must_be_bound(self):
        self.binding()
        self.price.primary_evidence=self.proof_for_source(cluster=self.contract.cluster)
        self.blocked('price_source_link_required')

    def test_optional_supporting_source_is_not_exempt(self):
        self.binding(); proof=self.proof_for_source(cluster=self.contract.cluster)
        self.price.supporting_evidence.add(proof)
        self.blocked('supporting_evidence_source_link_required:'+str(proof.id))

    def test_supporting_source_wrong_exact_version_rejected(self):
        self.binding(); proof=self.proof_for_source()
        other=ContractVersion.objects.create(cluster=self.contract.cluster,version=2,
            name='Synthetic alternate',primary_evidence=self.proof)
        self.bind_proof(proof,contract=other);self.price.supporting_evidence.add(proof)
        self.blocked('supporting_evidence_wrong_contract_version:'+str(proof.id))

    def test_field_source_legacy_cluster_alone_is_insufficient(self):
        self.binding();proof=self.proof_for_source(cluster=self.contract.cluster)
        self.price.field_evidence['scope']=str(proof.id)
        self.blocked('field_evidence_source_link_required:scope')

    def test_additional_declared_field_pointer_also_checked(self):
        self.binding();proof=self.proof_for_source()
        self.price.field_evidence['tax_basis']=str(proof.id)
        self.price.field_states['tax_basis']='confirmed'
        self.blocked('field_evidence_source_link_required:tax_basis')

    def test_unconfirmed_additional_field_is_not_used(self):
        self.binding();self.price.field_evidence['tax_basis']=str(self.proof.id)
        self.blocked('field_not_confirmed:tax_basis')

    def test_contract_primary_authority_source_separately_checked(self):
        self.binding();proof=self.proof_for_source()
        ContractVersion.objects.filter(pk=self.contract.id).update(primary_evidence=proof)
        self.blocked('contract_authority_evidence_source_link_required')

    def test_all_proof_roles_reject_incomplete_extraction(self):
        self.binding()
        for state in ['partial','unsupported','failed',None]:
            proof=self.proof_for_source(observation={} if state is None else {'extraction_state':state})
            self.bind_proof(proof)
            with self.subTest(role='authority',state=state):
                self.blocked('authority_evidence_incomplete_extraction',self.publication(proof))
            old=self.price.primary_evidence;self.price.primary_evidence=proof
            with self.subTest(role='primary',state=state):self.blocked('price_evidence_incomplete_extraction')
            self.price.primary_evidence=old
            self.price.field_evidence['scope']=str(proof.id)
            with self.subTest(role='field',state=state):self.blocked('field_evidence_incomplete_extraction:scope')
            self.price.field_evidence['scope']=str(self.proof.id)
            self.price.supporting_evidence.add(proof)
            with self.subTest(role='support',state=state):self.blocked('supporting_evidence_incomplete_extraction')
            self.price.supporting_evidence.remove(proof)

    def test_rejected_parser_release_cannot_be_labeled_parsed_to_publish(self):
        self.binding();proof=self.proof_for_source(method='source_preserving_parser',version='T07-native-v1')
        self.bind_proof(proof)
        self.blocked('authority_evidence_parser_release_rejected',self.publication(proof))

    def test_ocr_candidate_remains_auxiliary_even_if_labeled_parsed(self):
        self.binding();proof=self.proof_for_source(method='local_ocr_candidate')
        self.bind_proof(proof);self.price.field_evidence['price']=str(proof.id)
        self.blocked('field_evidence_unreviewed_ocr:price')

    def test_native_parser_evidence_requires_intact_extraction_snapshot(self):
        self.binding();proof=self.proof_for_source(method='source_preserving_parser',version='T07-native-v2')
        self.bind_proof(proof)
        self.blocked('authority_evidence_extraction_snapshot_invalid',self.publication(proof))

    def test_whole_file_support_cannot_be_used_as_specific_proof(self):
        self.binding();proof=self.proof_for_source(locator={'kind':'file'})
        # Link supported by a separate specific proof on the same occurrence.
        specific=Evidence.objects.create(occurrence=proof.occurrence,key='body',locator_raw='p1',
            locator={'kind':'pdf','page':1},extraction_method='synthetic_full_fixture',
            extraction_version='fixture-v1',raw_observation={'extraction_state':'parsed'})
        self.bind_proof(specific);self.price.supporting_evidence.add(proof)
        self.blocked('supporting_evidence_needs_specific_locator')

    def test_source_permission_revoked_for_supporting_proof_blocks_publication(self):
        self.binding();proof=self.proof_for_source();self.bind_proof(proof)
        self.price.supporting_evidence.add(proof)
        SourceGrant.objects.filter(user=self.approver,occurrence=proof.occurrence).update(revoked_at=timezone.now())
        self.blocked('supporting_evidence_permission')

    def test_stale_actor_permission_cache_not_used(self):
        self.binding();self.assertTrue(self.approver.has_perm('core.publish_price'))
        self.approver.user_permissions.clear()
        self.blocked('price_publish_permission_required')

    def test_stale_actor_disabled_in_database_not_used(self):
        self.binding();User.objects.filter(pk=self.approver.pk).update(is_active=False)
        self.blocked('price_publish_permission_required')

    def test_global_superuser_does_not_replace_source_grants(self):
        self.binding();User.objects.filter(pk=self.approver.pk).update(is_superuser=True,is_staff=True)
        SourceGrant.objects.filter(user=self.approver).delete()
        self.blocked('price_source_permission_required')

    def test_unverified_supporting_controlled_source_rejected(self):
        self.binding();proof=self.proof_for_source();self.bind_proof(proof)
        SourceAsset.objects.filter(pk=proof.occurrence.asset_id).update(verified_sha256=None)
        self.price.supporting_evidence.add(proof)
        self.blocked('supporting_evidence_controlled_source_not_verified')

    def test_complete_native_docx_parse_with_exact_binding_has_positive_path(self):
        # Actual controlled import + parser; bytes exist only in a temporary dir.
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=Path(tmp.name);original=root/'original';original.mkdir()
        content=zip_bytes({'[Content_Types].xml':'<Types/>',
            'word/document.xml':'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>合成合同仅用于工程测试，单价10.00，单位m。</w:t></w:r></w:p></w:body></w:document>'})
        (original/'synthetic.docx').write_bytes(content)
        self.actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',
            codename__in=['add_sourceasset','add_extractionsnapshot']))
        # Permission caches created by earlier setup must not determine parsing.
        actor=User.objects.get(pk=self.actor.pk);storage=LocalStorage(root/'controlled')
        import_batch(records=[{'id':'SYN-NATIVE','path':'synthetic.docx','sha256':hashlib.sha256(content).hexdigest(),
            'bytes':len(content),'extension':'.docx'}],namespace='B3.1-native',idempotency_key=uuid.uuid4(),
            actor=actor,source_root=original,storage=storage)
        source=SourceOccurrence.objects.get(registry_id='SYN-NATIVE')
        extraction=parse_occurrence(source.id,actor=actor,storage=storage)
        self.assertEqual(extraction.state,'parsed')
        proof=Evidence.objects.get(occurrence=source,extraction_method='source_preserving_parser')
        for person in self.people:SourceGrant.objects.create(user=person,occurrence=source,can_review=True)
        # Test-only SQL supplies a fixture authority; not a real confirmation API.
        ContractVersion.objects.filter(pk=self.contract.id).update(primary_evidence=proof)
        self.bind_proof(proof);self.binding()
        self.price.primary_evidence=proof
        self.price.field_evidence={key:str(proof.id) for key in self.price.field_evidence}
        self.assertEqual(publication_blockers(self.price,self.approver),[])
        self.publication(proof).save();self.assertEqual(PricePublication.objects.count(),1)
        PricePublication.objects.all().delete()  # Disposable memory-only test row.
        ExtractionSnapshot.objects.filter(pk=extraction.pk).update(payload_sha256='0'*64)
        self.blocked('authority_evidence_extraction_snapshot_invalid',self.publication(proof))

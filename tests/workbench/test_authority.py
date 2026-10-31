"""Positive publication is synthetic and memory-only; proves exact binding guard."""
import uuid
from datetime import date
from decimal import Decimal
from django.contrib.auth.models import Permission,User
from django.core.exceptions import ValidationError
from django.test import TestCase
from backend.core.models import (SourceAsset,SourceOccurrence,Evidence,SourceGrant,CaseCluster,ContractVersion,ScopeZone,
    PriceLine,PriceRevision,ReviewDecision,PricePublication)
from backend.core.validation import canonical_digest
from backend.catalog.linking import change_links,propose_links,current_link

class AuthorityTests(TestCase):
    def setUp(self):
        self.people=[User.objects.create_user('synthetic-'+str(n)) for n in range(3)]
        self.actor=self.people[0];self.approver=self.people[2]
        self.actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=['add_catalogchange','confirm_catalog_link']))
        self.approver.user_permissions.add(Permission.objects.get(codename='publish_price',content_type__app_label='core'))
        asset=SourceAsset.objects.create(sha256='a'*64,size_bytes=10,extension='.pdf',verified_sha256='a'*64,storage_key='objects/aa/'+'a'*64)
        self.source=SourceOccurrence.objects.create(asset=asset,registry_namespace='synthetic',registry_id='ONLY-FIXTURE',original_path='synthetic.pdf')
        self.proof=Evidence.objects.create(occurrence=self.source,key='p1',locator_raw='Synthetic p1',locator={'kind':'pdf','page':1},
            extraction_method='synthetic_full_fixture',extraction_version='fixture-v1',raw_text='Synthetic, not a business price',
            raw_observation={'extraction_state':'parsed','fixture_only':True})
        for person in self.people:SourceGrant.objects.create(user=person,occurrence=self.source,can_review=True)
        cluster=CaseCluster.objects.create(key='synthetic-only',name='Synthetic only',kind='project')
        self.contract=ContractVersion.objects.create(cluster=cluster,version=1,name='Synthetic confirmed fixture',authority_state='confirmed',primary_evidence=self.proof,snapshot={'fixture_only':True},
            applicability_confirmed=True,validity_from=date(2026,1,1),validity_to=date(2026,12,31))
        zone=ScopeZone.objects.create(contract=self.contract,key='synthetic')
        line=PriceLine.objects.create(contract=self.contract,zone=zone,source_line_key='synthetic')
        snapshot={'fixture_only':True,'business_approved':False}
        self.price=PriceRevision.objects.create(line=line,revision=1,input_key='synthetic',snapshot_sha256=canonical_digest(snapshot),source_snapshot=snapshot,
            primary_evidence=self.proof,text_kind='reviewed_transcription',stage='contract_signed',quantity_basis_kind='synthetic',
            unit_raw='m',unit_id='m',unit_price_raw='10.00',unit_price_value=Decimal('10.00'),currency='CNY',tax_basis='included',
            supply_mode='synthetic_supply',measurement_basis='synthetic',
            field_states={k:'confirmed' for k in ['price','unit','scope','stage','authority']},
            field_evidence={k:str(self.proof.id) for k in ['price','unit','scope','stage','authority']})
        label={'fixture_only':True}
        self.reviews=[ReviewDecision.objects.create(price=self.price,reviewer=self.people[n],slot='review_'+str(n+1),outcome='accept',
            label=label,label_sha256=canonical_digest(label),reason='Synthetic memory-only test',evidence=self.proof) for n in range(2)]

    def binding(self,state='confirmed',contract=None):
        contract=contract or self.contract
        entry={'occurrence_id':str(self.source.id),'expected_revision_id':None,'cluster_id':str(contract.cluster_id),
            'contract_id':str(contract.id),'state':state,'relation_kind':'contract_text','reasoning':{'fixture_only':True},'evidence_ids':[str(self.proof.id)]}
        if state=='confirmed':return change_links(entries=[entry],actor=self.actor,operation='confirm',reason='Synthetic only',idempotency_key=uuid.uuid4())
        return propose_links(entries=[entry],actor=self.actor,reason='Synthetic only',idempotency_key=uuid.uuid4())

    def publication(self,proof=None):
        return PricePublication(price=self.price,review_1=self.reviews[0],review_2=self.reviews[1],approver=self.approver,
            authority_evidence=proof or self.proof,approved_scope={'fixture_only':True},approved_snapshot_sha256=self.price.snapshot_sha256)

    def test_positive_binding_does_not_require_mutating_legacy_source_cluster(self):
        self.binding();self.publication().save()
        self.assertEqual(PricePublication.objects.count(),1);self.source.refresh_from_db();self.assertIsNone(self.source.cluster_id)

    def test_candidate_binding_cannot_supply_authority(self):
        self.binding('candidate')
        with self.assertRaises(ValidationError) as caught:self.publication().save()
        self.assertIn('authority_source_link_unconfirmed',str(caught.exception));self.assertEqual(PricePublication.objects.count(),0)

    def test_same_cluster_other_contract_version_cannot_supply_authority(self):
        other=ContractVersion.objects.create(cluster=self.contract.cluster,version=2,name='Synthetic alternate',primary_evidence=self.proof)
        self.binding(contract=other)
        with self.assertRaises(ValidationError) as caught:self.publication().save()
        self.assertIn('authority_evidence_wrong_contract_version',str(caught.exception))

    def test_partial_authority_proof_rejected_even_with_confirmed_binding(self):
        self.binding()
        proof=Evidence.objects.create(occurrence=self.source,key='partial',locator_raw='p1',locator={'kind':'pdf','page':1},extraction_method='fixture',extraction_version='partial-fixture',raw_observation={'extraction_state':'partial'})
        with self.assertRaises(ValidationError) as caught:self.publication(proof).save()
        self.assertIn('authority_evidence_incomplete_extraction',str(caught.exception))

    def test_whole_file_authority_proof_not_sufficient(self):
        self.binding()
        proof=Evidence.objects.create(occurrence=self.source,key='file',locator_raw='whole',locator={'kind':'file'},extraction_method='fixture',extraction_version='file-fixture')
        with self.assertRaises(ValidationError) as caught:self.publication(proof).save()
        self.assertIn('authority_evidence_needs_specific_locator',str(caught.exception))

    def test_missing_binding_still_blocks_null_legacy_source(self):
        with self.assertRaises(ValidationError) as caught:self.publication().save()
        self.assertIn('authority_source_link_required',str(caught.exception))

"""The core trace must follow the associated version and preserve source privacy."""
import uuid
from django.test import TestCase
from django.utils import timezone
from backend.core.models import ContractVersion,SourceGrant
from backend.workbench.services import contract_navigation
from backend.catalog.linking import change_links,current_link
from backend.catalog.authority import save_authority
from tests.pricing import test_mapping
from tests.catalog import test_authority_service

class PriceTraceTests(TestCase):
    setUp=test_mapping.MappingTests.setUp
    build=test_mapping.MappingTests.build

    def test_price_trace_stays_on_associated_version_when_newer_exists(self):
        ContractVersion.objects.create(cluster=self.contract.cluster,version=2,name='new unreviewed version',primary_evidence=self.contract.primary_evidence,supersedes=self.contract)
        response=self.client.get('/price-candidates/FIXN-BOQ-r8/')
        self.assertContains(response,'核对合同身份与适用条件')
        self.assertContains(response,'/contracts/'+str(self.contract.id)+'/')
        self.assertEqual(response.context['contract_navigation']['version'],1)
        self.assertContains(response,'未批准候选')

    def test_source_and_price_trace_share_exact_contract(self):
        response=self.client.get('/documents/'+self.package['records'][0]['association']['revision_id']+'/')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context['contract_navigation']['id'],str(self.contract.id))

    def test_changed_association_does_not_retarget_old_price_mapping(self):
        source=self.sources['FIXN'];old=current_link(source.id)
        change_links(actor=self.actor,operation='relink',reason='synthetic changed association',idempotency_key=uuid.uuid4(),entries=[{'occurrence_id':str(source.id),'expected_revision_id':str(old.id),'cluster_id':str(self.contract.cluster_id),'contract_id':str(self.contract.id),'relation_kind':'boq_detail','state':'candidate','reasoning':{'blockers':[]},'evidence_ids':old.evidence_ids}])
        self.assertEqual(self.client.get('/price-candidates/FIXN-BOQ-r8/').status_code,404)

class AuthorityTracePrivacyTests(TestCase):
    setUp=test_authority_service.AuthorityServiceTests.setUp
    payload=test_authority_service.AuthorityServiceTests.payload

    def test_all_authority_sources_required_for_navigation(self):
        version=save_authority(actor=self.actor,cluster_id=self.cluster.id,payload=self.payload('applicability',two=True),storage=self.storage)
        self.assertIsNotNone(contract_navigation(self.reader,version.id))
        SourceGrant.objects.filter(user=self.reader,occurrence=self.proofs[1].occurrence).update(revoked_at=timezone.now())
        self.assertIsNone(contract_navigation(self.reader,version.id))

    def test_invalid_authority_snapshot_cannot_offer_usable_navigation(self):
        version=save_authority(actor=self.actor,cluster_id=self.cluster.id,payload=self.payload(),storage=self.storage)
        snap=version.snapshot;snap['sha256']='0'*64;ContractVersion.objects.filter(pk=version.id).update(snapshot=snap)
        self.assertIsNone(contract_navigation(self.reader,version.id))

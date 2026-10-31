"""Actual parsed large synthetic source; browsing must preserve input without writes."""
import copy
import hashlib
import uuid
from xml.sax.saxutils import escape
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.core import signing
from backend.core.models import SourceOccurrence, Evidence, SourceGrant, ContractVersion, AuditEvent, CaseCluster
from backend.catalog.authority import save_authority
from backend.ingestion.registry import import_batch
from backend.ingestion.parsers.service import parse_occurrence
from backend.workbench import authority_views as ui
from tests.catalog import test_authority_service as fixtures
from tests.parsers.test_parsers import zip_bytes


class EvidencePickerTests(TestCase):
    payload=fixtures.AuthorityServiceTests.payload

    def setUp(self):
        fixtures.AuthorityServiceTests.setUp(self)
        paragraphs=['合成大包合同 '+str(self.values)]+[f'合成依据序号{i:03d}；只用于筛选验收。' for i in range(2,141)]
        # The positive confirmation must cite text that actually contains its observations.
        paragraphs[119]+='合成原文业务条件：'+str(self.values)
        raw=zip_bytes({'[Content_Types].xml':'<Types/>','word/document.xml':
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+
            ''.join('<w:p><w:r><w:t>'+escape(v)+'</w:t></w:r></w:p>' for v in paragraphs)+'</w:body></w:document>'})
        name='synthetic-large.docx';(self.original/name).write_bytes(raw)
        import_batch(records=[{'id':'AUTH-LARGE','path':name,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'extension':'.docx'}],
            namespace='C0-test-only',idempotency_key=uuid.uuid4(),actor=self.actor,source_root=self.original,storage=self.storage)
        self.source=SourceOccurrence.objects.get(registry_id='AUTH-LARGE')
        parse_occurrence(self.source.id,actor=self.actor,storage=self.storage)
        self.large=list(sorted(Evidence.objects.filter(occurrence=self.source,extraction_method='source_preserving_parser').select_related('occurrence__asset'),key=ui.evidence_order))
        self.assertEqual(len(self.large),140)
        self.proofs=[self.large[0],self.proofs[1]]
        self.cluster=CaseCluster.objects.create(key='C0-test-large',name='合成大包',kind='project')
        self.base=ContractVersion.objects.create(cluster=self.cluster,version=1,name='合成大包',primary_evidence=self.large[0],snapshot={'fixture_only':True,'blockers':['signature_question']})
        for actor,review in [(self.actor,True),(self.reader,False)]:SourceGrant.objects.create(user=actor,occurrence=self.source,can_review=review)
        self.patch=patch.object(ui,'storage',return_value=self.storage);self.patch.start();self.addCleanup(self.patch.stop)
        self.client.force_login(self.actor)
        self.url=reverse('workbench:authority_review',args=[self.base.id])
        response=self.client.get(self.url);self.assertEqual(response.status_code,200)
        self.data=copy.deepcopy(response.context['form'])

    def browse(self,**kwargs):
        self.data.update({'picker_action':'filter',**kwargs})
        before=(ContractVersion.objects.count(),AuditEvent.objects.count())
        response=self.client.post(self.url,self.data)
        self.assertEqual(before,(ContractVersion.objects.count(),AuditEvent.objects.count()))
        if response.status_code==200:self.data=copy.deepcopy(response.context['form'])
        return response

    def test_complete_membership_small_page_no_raw_text_token(self):
        baseline=signing.loads(self.data['baseline'],salt=ui.SALT)
        self.assertEqual(len(baseline['proofs']),140)
        self.assertTrue(all('text' not in p for p in baseline['proofs']))
        response=self.browse();self.assertEqual(len(response.context['picker']['page']),25)
        self.assertLessEqual(len(response.context['proofs']),26)

    def test_search_beyond_101_and_save_exact_selected_proof(self):
        response=self.browse(proof_q='序号120',reason='未保存说明',identity_value='大包合成观察',identity_reason='具体定位理由')
        self.assertContains(response,'序号120');target=response.context['picker']['page'][0]['id']
        self.data.update({'proof_'+target:'on','identity_evidence_id':target})
        response=self.browse(proof_q='序号002')
        self.assertEqual(response.context['form']['reason'],'未保存说明')
        self.assertEqual(response.context['form']['identity_reason'],'具体定位理由')
        self.assertIn(target,{p['id'] for p in response.context['picker']['retained']})
        self.data.pop('picker_action');self.data['operation']='candidate'
        response=self.client.post(self.url,self.data);self.assertEqual(response.status_code,302)
        newest=ContractVersion.objects.latest('version')
        self.assertEqual(newest.snapshot['content']['request']['observations']['identity']['evidence_id'],target)
        self.assertIn(target,newest.snapshot['content']['request']['sources'][0]['evidence_ids'])

    def test_paging_retains_explicit_and_implicit_proofs(self):
        target=str(self.large[24].id)
        self.data.update({'proof_'+target:'on','scope_value':'未保存范围','scope_evidence_id':str(self.large[119].id),'scope_reason':'理由'})
        response=self.browse(picker_action='next')
        self.assertEqual(response.context['picker']['page'].number,2)
        self.assertEqual(response.context['form']['scope_value'],'未保存范围')
        self.assertTrue({target,str(self.large[119].id)}<={p['id'] for p in response.context['picker']['retained']})

    def test_empty_result_and_clear_preserve_selected_and_input(self):
        self.data.update(reason='待保存输入',unresolved='signature_question\nnew_question')
        response=self.browse(proof_q='不存在的关键词')
        self.assertEqual(response.context['picker']['page'].paginator.count,0)
        self.assertEqual(len(response.context['picker']['retained']),1)
        response=self.browse(picker_action='clear')
        self.assertEqual(response.context['picker']['page'].paginator.count,140)
        self.assertEqual(response.context['form']['reason'],'待保存输入')
        self.assertEqual(response.context['form']['unresolved'],'signature_question\nnew_question')

    def test_unchecking_retained_checkbox_removes_unreferenced_proof(self):
        target=str(self.large[119].id);self.data['proof_'+target]='on'
        self.browse();self.data.pop('proof_'+target)
        response=self.browse(proof_q='序号002')
        self.assertNotIn(target,{p['id'] for p in response.context['picker']['retained']})

    def test_source_and_position_filter_exact(self):
        response=self.browse(proof_source=str(self.source.id),proof_position=self.large[119].locator['block'],proof_q='序号120')
        self.assertEqual([p['id'] for p in response.context['picker']['page']],[str(self.large[119].id)])
        response=self.browse(proof_source=str(self.proofs[1].occurrence_id))
        self.assertEqual(response.context['picker']['page'].paginator.count,0)
        self.assertNotContains(response,'合成补充材料')

    def test_revoked_grant_filter_hides_context(self):
        SourceGrant.objects.filter(user=self.actor,occurrence=self.source).update(revoked_at=timezone.now())
        response=self.browse(proof_q='序号120')
        self.assertEqual(response.status_code,404);self.assertNotContains(response,'序号120',status_code=404)

    def test_changed_proof_filter_preserves_reason_but_not_changed_text(self):
        Evidence.objects.filter(pk=self.large[119].id).update(raw_text='不应展示的变更正文')
        response=self.browse(proof_q='序号120',reason='尚未保存的说明')
        self.assertEqual(response.status_code,409)
        self.assertContains(response,'尚未保存的说明',status_code=409)
        self.assertNotContains(response,'不应展示的变更正文',status_code=409)

    def test_changed_original_file_filter_rejected(self):
        (self.storage.root/self.source.asset.storage_key).write_bytes(b'changed')
        self.assertNotEqual(self.browse().status_code,200)

    def test_stale_version_filter_preserves_input_no_save(self):
        save_authority(actor=self.actor,cluster_id=self.cluster.id,payload=self.payload(),storage=self.storage)
        response=self.browse(reason='陈旧但保留的输入')
        self.assertEqual(response.status_code,409);self.assertContains(response,'陈旧但保留的输入',status_code=409)

    def test_foreign_or_file_proof_not_added_by_filter(self):
        for proof in [self.proofs[1],Evidence.objects.get(occurrence=self.source,locator__kind='file')]:
            self.data['scope_evidence_id']=str(proof.id)
            self.assertEqual(self.browse().status_code,400)

    def test_invalid_page_is_safe_and_filter_requires_csrf(self):
        self.assertEqual(self.browse(picker_action='apply',proof_page='invalid').context['picker']['page'].number,1)
        self.client.handler.enforce_csrf_checks=True
        self.assertEqual(self.client.post(self.url,self.data).status_code,403)

    def test_reader_cannot_browse_review_form(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.browse().status_code,404)

    def test_changed_association_filter_rejected(self):
        from backend.catalog.linking import change_links
        change_links(actor=self.actor,operation='relink',reason='合成新归属',idempotency_key=uuid.uuid4(),entries=[{
            'occurrence_id':str(self.source.id),'expected_revision_id':None,'cluster_id':str(self.cluster.id),
            'contract_id':str(self.base.id),'relation_kind':'contract_text','state':'candidate',
            'reasoning':{'blockers':[]},'evidence_ids':[str(self.large[0].id)]}])
        self.assertEqual(self.browse(reason='保留输入').status_code,409)

    def test_large_package_complete_confirmation_uses_existing_guards(self):
        self.browse(proof_q='序号120')
        target=str(self.large[119].id)
        for field,value in self.values.items():
            self.data.update({field+'_value':value,field+'_evidence_id':target,field+'_reason':'合成测试判断'})
        self.data.update(operation='applicability',reason='临时合成验收',issue_signature_question_reason='合成疑点已说明',issue_signature_question_proof=target)
        self.data.pop('picker_action')
        self.assertEqual(self.client.post(self.url,self.data).status_code,302)
        newest=ContractVersion.objects.latest('created_at')
        self.assertTrue(newest.applicability_confirmed)
        self.assertEqual(newest.snapshot['content']['request']['observations']['scope']['evidence_id'],target)

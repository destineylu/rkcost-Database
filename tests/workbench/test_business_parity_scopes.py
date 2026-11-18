"""Isolated role/contract boundary tests; not evidence of real historical approval."""
from django.test import TestCase,override_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from backend.core.document_models import DocumentAccessRule
from backend.core.models import AuditEvent,SourceGrant,FrameworkControlProposal
from backend.suppliers.models import ContractPerformance,SupplierChangeLog,SupplierEvaluation
from tests.settlement import test_formal_business as fixture
from tests.settlement import test_compliance_controls as control_fixture


@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class ScopedBusinessParityTests(TestCase):
    def setUp(self):
        fixture.FormalBusinessTests.setUp(self)
        self.actor=get_user_model().objects.create_user('scoped-business-employee')
        self.actor.user_permissions.add(*Permission.objects.filter(codename__in=[
            'view_supplier','manage_supplier_records','evaluate_supplier','view_business_settlement',
            'confirm_framework_terms','submit_work_order','view_nativeexcelpricecandidate']))
        self.occurrence=self.agreement.primary_evidence.occurrence
        self.grant(self.actor,self.occurrence)
        self.mode=override_settings(DOCUMENT_PERMISSIONS_ENABLED=True)
        self.mode.enable();self.addCleanup(self.mode.disable)
        self.client.force_login(self.actor)

    def grant(self,user,occurrence):
        return DocumentAccessRule.objects.create(user=user,occurrence=occurrence,actions=['search','preview','copy'],
            effect='allow',reason='仅授权一份隔离合同，不授予全局权限',created_by=self.owner)

    def test_employee_home_original_layout_and_scoped_counts(self):
        response=self.client.get('/')
        self.assertTemplateUsed(response,'workbench/home.html')
        self.assertEqual(response.context['authorized_total'],1)
        self.assertEqual(response.context['status']['history_rows'],len(self.rows))
        self.assertFalse(self.actor.is_superuser)
        self.assertEqual(SourceGrant.objects.filter(user=self.actor).count(),0)

    def test_profile_visible_then_revoke_and_outsider_denied(self):
        route='/suppliers/records/'+str(self.ledger.supplier_id)+'/'
        self.assertTemplateUsed(self.client.get(route),'workbench/suppliers_mgmt/record.html')
        DocumentAccessRule.objects.filter(user=self.actor).update(effect='deny')
        self.assertEqual(self.client.get(route).status_code,403)
        self.assertNotContains(self.client.get('/suppliers/records/'),self.ledger.supplier.name)

    def test_performance_edit_saves_and_audits_without_business_amount_changes(self):
        route='/suppliers/performance/'+str(self.ledger.pk)+'/'
        response=self.client.post(route,{'service_scope':'隔离授权合同服务范围','owner_name':'隔离经办人'})
        self.assertEqual(response.status_code,302)
        self.assertEqual(ContractPerformance.objects.get(contract=self.ledger).owner_name,'隔离经办人')
        self.assertTrue(SupplierChangeLog.objects.filter(actor=self.actor,action='contract_performance_registered').exists())
        self.assertTemplateUsed(self.client.get(route),'workbench/suppliers_mgmt/contract.html')
        before=ContractPerformance.objects.get(contract=self.ledger).owner_name
        DocumentAccessRule.objects.filter(user=self.actor).update(effect='deny')
        self.assertEqual(self.client.post(route,{'owner_name':'不应保存'}).status_code,403)
        self.assertEqual(ContractPerformance.objects.get(contract=self.ledger).owner_name,before)

    def test_read_permission_never_implies_edit_permission(self):
        self.actor.user_permissions.remove(*Permission.objects.filter(codename='manage_supplier_records'))
        response=self.client.post('/suppliers/performance/'+str(self.ledger.pk)+'/',{'owner_name':'未授权写入'})
        self.assertEqual(response.status_code,200)
        self.assertFalse(ContractPerformance.objects.filter(contract=self.ledger).exists())

    def test_evaluation_create_save_independent_confirm_and_scope(self):
        route='/suppliers/evaluations/new/'
        response=self.client.post(route,{'contract':str(self.ledger.pk),'table':'4.2','period':'隔离测试'})
        self.assertEqual(response.status_code,302)
        item=SupplierEvaluation.objects.get(contract=self.ledger)
        self.assertTrue(SupplierChangeLog.objects.filter(actor=self.actor,action='supplier_evaluation_create').exists())
        from tests.workbench.test_supplier_policy import full_marks
        post={'action':'save','rated_year':'2026'}
        for code,values in full_marks('4.2').items():
            for key,value in values.items():post[key+'_'+code]=value
        detail='/suppliers/evaluations/'+str(item.pk)+'/'
        self.client.post(detail,post)
        item.refresh_from_db();self.assertTrue(item.items)
        self.assertTrue(SupplierChangeLog.objects.filter(actor=self.actor,action='supplier_evaluation_draft_saved').exists())
        self.client.post(detail,{'action':'confirm'})
        item.refresh_from_db();self.assertEqual(item.state,'draft')
        other=get_user_model().objects.create_user('scoped-independent-evaluator')
        other.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier','evaluate_supplier']))
        self.grant(other,self.occurrence);self.client.force_login(other)
        self.client.post(detail,{'action':'confirm'})
        item.refresh_from_db();self.assertEqual(item.state,'confirmed')
        DocumentAccessRule.objects.filter(user=other).update(effect='deny')
        self.assertEqual(self.client.get(detail).status_code,403)
        self.assertNotContains(self.client.get('/suppliers/evaluations/'),self.ledger.contract_number)

    def test_control_allocation_submits_and_foreign_evidence_is_rejected(self):
        # Existing controlled measurement fixture; grants only its specific identity.
        proof=control_fixture.ComplianceControlTests.measurement(self)
        self.grant(self.actor,proof.occurrence)
        route='/business/contracts/'+str(self.agreement.pk)+'/controls/'
        payload={'checked':'yes','action':'allocation','evidence_id':str(proof.pk),
            'parts':'隔离A段|3.5\n隔离B段|6.5','scope':'隔离明确计量分配适用范围','reason':'隔离核对原件总量及分段数量'}
        # Copy rights never imply the original contract-review capability.
        self.assertEqual(self.client.post(route,payload).status_code,403)
        SourceGrant.objects.create(user=self.actor,occurrence=self.occurrence,can_review=True)
        response=self.client.post(route,payload)
        self.assertEqual(response.status_code,302)
        proposal=FrameworkControlProposal.objects.get(contract=self.agreement)
        self.assertTrue(AuditEvent.objects.filter(actor=self.actor).exists())
        DocumentAccessRule.objects.filter(user=self.actor,occurrence=proof.occurrence).update(effect='deny')
        self.assertEqual(self.client.get(route).status_code,403)
        self.assertEqual(self.client.post(route,payload).status_code,403)
        self.assertEqual(FrameworkControlProposal.objects.filter(contract=self.agreement).count(),1)

    def test_supplier_global_record_refuses_unproven_attachment_but_contract_edit_remains_scoped(self):
        from backend.suppliers.models import HistoricalContract
        HistoricalContract.objects.create(key='isolated-hidden-attachment',supplier=self.ledger.supplier,
            title='不应泄漏的历史合同',folder='秘密项目',kind='purchase',state='confirmed',
            sources=[{'path':'/unregistered/private.docx','sha256':'f'*64}],rule_version='isolated')
        response=self.client.get('/suppliers/records/'+str(self.ledger.supplier_id)+'/')
        self.assertEqual(response.status_code,403)
        self.assertNotContains(self.client.get('/suppliers/records/'),'不应泄漏')
        route='/suppliers/performance/'+str(self.ledger.pk)+'/'
        self.assertEqual(self.client.post(route,{'owner_name':'仅当前授权合同'}).status_code,302)
        self.assertEqual(ContractPerformance.objects.get(contract=self.ledger).owner_name,'仅当前授权合同')

    def test_invalid_or_foreign_evaluation_contract_is_denied_without_writes(self):
        import uuid
        for value in [str(uuid.uuid4()),'../../secret']:
            self.assertEqual(self.client.post('/suppliers/evaluations/new/',{'contract':value,'table':'4.2'}).status_code,403)
        self.assertFalse(SupplierEvaluation.objects.exists())

    def test_price_relations_keep_fields_and_filter_unknown_related_source(self):
        import uuid
        from backend.core.models import PriceEvidenceRelation
        self.actor.user_permissions.add(*Permission.objects.filter(codename__in=['view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']))
        PriceEvidenceRelation.objects.create(relation_key='a'*64,left_kind='NATIVE',left_key=str(self.rows[0].pk),
            right_kind='NATIVE',right_key=str(uuid.uuid4()),relation='candidate',confidence='0.9',
            basis={'private_file':'秘密项目报价.xlsx'},rule_version='isolated')
        response=self.client.get('/prices/unified/NATIVE/'+str(self.rows[0].pk)+'/')
        self.assertTemplateUsed(response,'workbench/unified_relations.html')
        self.assertNotContains(response,'秘密项目报价.xlsx')
        self.assertContains(response,'原始单价')

    def test_analytics_requires_ai_and_returns_only_authorized_source_groups(self):
        self.actor.user_permissions.add(*Permission.objects.filter(codename__in=['view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']))
        self.assertEqual(self.client.get('/analytics/').status_code,403)
        rule=DocumentAccessRule.objects.get(user=self.actor)
        rule.actions+=['ai'];rule.save()
        response=self.client.get('/analytics/')
        self.assertTemplateUsed(response,'workbench/analysis/analytics.html')
        self.assertGreater(response.context['count'],0)
        self.assertTrue(all(row['sha']==self.occurrence.asset.sha256 for row in response.context['rows']))

    def test_supplier_profile_write_audited_and_foreign_rectification_rejected(self):
        from backend.suppliers.models import Supplier,SupplierLicense,Rectification
        from datetime import date
        route='/suppliers/records/'+str(self.ledger.supplier_id)+'/action/'
        response=self.client.post(route,{'action':'license','license_type':'隔离营业执照','number':'ISOLATED-LICENSE'})
        self.assertEqual(response.status_code,302)
        self.assertTrue(SupplierLicense.objects.filter(supplier=self.ledger.supplier,number='ISOLATED-LICENSE').exists())
        self.assertTrue(SupplierChangeLog.objects.filter(actor=self.actor,action='supplier_license_registered').exists())
        other=Supplier.objects.create(name='隔离未授权供应商',supplier_code='ISO-PRIVATE')
        target=Rectification.objects.create(supplier=other,source='other',facts='隔离事实',evidence='隔离依据',
            requirement='隔离整改',deadline=date.today(),responsible='隔离负责人',reviewer=self.actor,created_by=self.owner)
        self.assertEqual(self.client.post(route,{'action':'review_rectification','rectification':str(target.pk),'conclusion':'passed'}).status_code,403)
        target.refresh_from_db();self.assertEqual(target.review_conclusion,'')
        DocumentAccessRule.objects.filter(user=self.actor).update(effect='deny')
        self.assertEqual(self.client.post(route,{'action':'license','license_type':'禁止保存'}).status_code,403)
        self.assertEqual(SupplierLicense.objects.filter(supplier=self.ledger.supplier).count(),1)

    def test_malformed_control_proposal_is_invisible_instead_of_server_error(self):
        from backend.workbench.framework_control_views import proposal_visible
        from types import SimpleNamespace
        for payload in [{'evidence_id':'../../invalid'},[],{'evidence_id':str(self.agreement.primary_evidence_id),'publication_ids':{}}]:
            self.assertFalse(proposal_visible(self.actor,SimpleNamespace(payload=payload)))

    def test_agreement_ledger_package_counts_navigation_and_guessed_key_scope(self):
        from pathlib import Path
        from unittest.mock import patch
        from backend.workbench import framework_agreements as fa
        source=self.occurrence
        path=Path(source.original_path)
        item={'name':path.name,'relative':path.name,'kind':'price','kind_label':'清单','size_kb':1,'suffix':'xlsx','ingested':False}
        package={'name':path.parent.name,'key':fa.key_for(path.parent.name),'files':[item,dict(item,name='秘密合同.xlsx',relative='秘密合同.xlsx')],
            'price_files':[item],'years':'','parties':[],'file_count':2,'price_doc_count':0,'contract_count':0,'ingested_price_files':0,'ingested_rows':0}
        with patch.object(fa,'scan',return_value=[package]),patch.object(fa,'root',return_value=path.parent.parent),patch.object(fa,'file_sha',return_value=source.asset.sha256):
            result=self.client.get('/framework/agreements/')
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.context['agreements'][0]['file_count'],1)
            self.assertNotContains(result,'秘密合同.xlsx')
            url='/framework/agreements/'+package['key']+'/'
            self.assertEqual(self.client.get(url).status_code,200)
            result=self.client.get(url,{'file':path.name})
            self.assertEqual(result.status_code,200)
            self.assertContains(result,str(source.pk)+'/preview')
            self.assertEqual(self.client.get('/framework/agreements/'+'0'*16+'/').status_code,404)
            DocumentAccessRule.objects.filter(user=self.actor).update(effect='deny')
            self.assertEqual(self.client.get(url).status_code,404)
            self.assertEqual(self.client.get('/framework/agreements/').context['totals']['agreements'],0)

    def test_supplier_profile_does_not_disclose_unknown_unbound_quote_source(self):
        from backend.suppliers.models import SupplierQuoteSource
        SupplierQuoteSource.objects.create(supplier=self.ledger.supplier,excel_source_id='NATIVE:00000000-0000-0000-0000-000000000001')
        self.assertEqual(self.client.get('/suppliers/records/'+str(self.ledger.supplier_id)+'/').status_code,403)
        self.assertEqual(self.client.get('/suppliers/performance/'+str(self.ledger.pk)+'/').status_code,200)

    def test_confirmed_historical_ledger_edit_does_not_require_new_formal_agreement(self):
        from backend.suppliers.models import HistoricalContract,SupplierProject,SupplierContract
        from backend.workbench.business_scope import ledger_ids
        from backend.core.models import ContractVersion
        import uuid
        old=SupplierContract.objects.create(supplier=self.ledger.supplier,project=self.ledger.project,
            title='隔离真实来源的历史台账',contract_number='ISO-HISTORY',base_amount='12.34')
        row=HistoricalContract.objects.create(key='isolated-history-only',supplier=old.supplier,contract=old,
            title=old.title,folder='隔离',kind='purchase',state='confirmed',rule_version='isolated',
            sources=[{'path':self.occurrence.original_path,'sha256':self.occurrence.asset.sha256}])
        before=ContractVersion.objects.count()
        self.assertIn(old.pk,ledger_ids(self.actor))
        route='/suppliers/performance/'+str(old.pk)+'/'
        self.assertEqual(self.client.post(route,{'owner_name':'隔离历史台账经办'}).status_code,302)
        self.assertEqual(ContractPerformance.objects.get(contract=old).owner_name,'隔离历史台账经办')
        self.assertEqual(ContractVersion.objects.count(),before)
        DocumentAccessRule.objects.filter(user=self.actor).update(effect='deny')
        self.assertNotIn(old.pk,ledger_ids(self.actor))
        self.assertEqual(self.client.post(route,{'owner_name':'越权'}).status_code,403)
        old.refresh_from_db();self.assertEqual(str(old.base_amount),'12.34')

    def test_pending_queue_preserves_admin_original_and_never_leaks_to_scoped_actor(self):
        admin=get_user_model().objects.create_superuser('isolated-parity-admin',password='test-only')
        self.client.force_login(admin)
        self.assertTemplateUsed(self.client.get('/data/pending/'),'workbench/intake_pending.html')
        self.client.force_login(self.actor)
        self.assertTemplateUsed(self.client.get('/data/pending/'),'workbench/documents/uploads.html')
        self.assertEqual(self.client.get('/suppliers/admissions/').status_code,403)
        self.assertTrue(AuditEvent.objects.filter(actor=self.actor,operation='document.legacy_denied',payload__route='supplier_admissions').exists())

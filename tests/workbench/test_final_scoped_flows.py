"""Isolated complete flows, not historical contract/approval evidence."""
import io,uuid
from pathlib import Path
from openpyxl import Workbook
from django.test import TestCase,override_settings
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from backend.core.models import AuditEvent,SourceGrant,WorkOrder,PricePublication,CaseCluster,SourceOccurrence
from backend.core.document_models import DocumentAccessRule,DocumentUpload
from backend.suppliers.models import SupplierAdmission,BusinessMasterCandidate,BusinessMasterDecision
from backend.core.validation import canonical_digest
from tests.settlement import test_formal_business as fixture

@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class FinalScopedFlowsTests(TestCase):
    publish=fixture.FormalBusinessTests.publish
    submit=fixture.FormalBusinessTests.submit
    approved_rule=fixture.FormalBusinessTests.approved_rule

    def setUp(self):
        fixture.FormalBusinessTests.setUp(self)
        self.publish();self.rule=self.approved_rule()
        self.actor=get_user_model().objects.create_user('final-scoped-employee')
        self.actor.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier','initiate_supplier_matters','view_business_settlement','submit_work_order','review_business_master','view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']))
        self.reviewer=self.first
        self.reviewer.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier','manage_supplier_records']))
        mode=override_settings(DOCUMENT_PERMISSIONS_ENABLED=True);mode.enable();self.addCleanup(mode.disable)
        folder=Path(settings.WORKBENCH_ROOT)/'document-library';folder.mkdir()
        anchor=folder/'隔离项目原附件.xlsx';anchor.write_bytes(self.path.read_bytes())
        SourceOccurrence.objects.create(asset=self.agreement.primary_evidence.occurrence.asset,cluster=self.agreement.cluster,
            original_path=str(anchor),registry_namespace='isolated-project-anchor',registry_id='anchor')
        for user in [self.actor,self.reviewer]:
            DocumentAccessRule.objects.create(user=user,occurrence=self.agreement.primary_evidence.occurrence,actions=['search','preview','copy'],effect='allow',reason='仅隔离协议原件',created_by=self.owner)
            DocumentAccessRule.objects.create(user=user,cluster=self.agreement.cluster,actions=['search','preview','copy','upload','review_upload'],effect='allow',reason='仅隔离项目',created_by=self.owner)
        book=Workbook();ws=book.active;ws.title='实际计量';ws.append(['项目名称','规格型号','单位','工程量']);ws.append(['隔离风机计量','隔离规格','台',4.5])
        raw=io.BytesIO();book.save(raw)
        from backend.workbench.document_uploads import stage,review
        self.upload=stage(self.actor,SimpleUploadedFile('隔离已审核工单.xlsx',raw.getvalue()),str(Path(settings.WORKBENCH_ROOT)/'document-library'),self.agreement.cluster)
        self.upload=review(self.reviewer,self.upload.pk,True,'隔离测试独立核对来源与结构，不批准工程量')
        self.client.force_login(self.actor)

    def test_approved_excel_work_preview_save_reopen_and_revoke_without_new_grants(self):
        route=f'/business/contracts/{self.agreement.pk}/work-orders/new/'
        before=SourceGrant.objects.count()
        response=self.client.post(route,{'action':'upload','upload_id':str(self.upload.pk)})
        self.assertEqual(response.status_code,302)
        key=response.url.split('preview_key=')[1]
        self.assertEqual(self.client.get(response.url).context['rows'][0]['quantity'],'4.5')
        pub=PricePublication.objects.filter(price__unit_price_raw='12.34').get()
        response=self.client.post(route,{'action':'create','preview_key':key,'checked':'yes','request_key':str(uuid.uuid4()),'rule_id':str(self.rule.pk),'project_name':'隔离真实HTTP工单测试','work_date':'2026-10-25','work_key':'ISOLATED-SCOPED-WORK',
            'publication_1':str(pub.pk),'name_1':'隔离风机计量','specification_1':'隔离规格','unit_1':'台','quantity_1':'4.5','category_1':'hvac','reason':'隔离测试核对已审核附件与实际工程量'})
        self.assertEqual(response.status_code,302,response.context['issue'] if response.context else response.content[:1000])
        work=WorkOrder.objects.get(key='ISOLATED-SCOPED-WORK')
        self.assertEqual(work.source_snapshot['lines'][0]['measurement_evidence_sha256'],self.upload.sha256)
        self.assertEqual(self.client.get(response.url).status_code,200)
        self.assertEqual(SourceGrant.objects.count(),before)
        self.assertTrue(AuditEvent.objects.filter(actor=self.actor,operation='document.work_attachment_preview').exists())
        DocumentAccessRule.objects.create(user=self.actor,occurrence=self.upload.occurrence,effect='deny',actions=['copy'],reason='撤回当前附件权限',created_by=self.owner)
        self.assertEqual(self.client.get(route+'?preview_key='+key).status_code,403)
        self.assertEqual(self.client.get(response.url).status_code,403)

    def test_foreign_project_attachment_rejected_before_evidence_or_work_write(self):
        other=CaseCluster.objects.create(key='ISO-FOREIGN',name='隔离另一项目',kind='project')
        DocumentUpload.objects.filter(pk=self.upload.pk).update(cluster=other)
        route=f'/business/contracts/{self.agreement.pk}/work-orders/new/'
        count=WorkOrder.objects.count()
        self.assertEqual(self.client.post(route,{'action':'upload','upload_id':str(self.upload.pk)}).status_code,403)
        self.assertEqual(WorkOrder.objects.count(),count)

    def application(self):
        response=self.client.post('/suppliers/admissions/new/',{'action':'save','name':'隔离新主体申请','scope_uploads':[str(self.upload.pk)],'scope_reviewers':[str(self.reviewer.pk)],'internal_code_reason':'隔离测试主体不属于正式业务'})
        self.assertEqual(response.status_code,302,response.content[:500])
        return SupplierAdmission.objects.get(created_by=self.actor)

    def test_admission_creator_independent_correction_resubmission_and_revocation(self):
        app=self.application();route=f'/suppliers/admissions/{app.pk}/'
        self.assertEqual(self.client.get(route).status_code,200)
        data={'action':'request_review','name':app.name,'scope_uploads':[str(self.upload.pk)],'scope_reviewers':[str(self.reviewer.pk)],'internal_code_reason':'隔离测试保留原主体说明'}
        self.assertEqual(self.client.post(route,data).status_code,302)
        app.refresh_from_db();self.assertEqual(app.basic['_nas_scope_v1']['status'],'awaiting_documents_review')
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.post(route,{'action':'return_for_correction','review_note':'隔离核查要求补正材料说明'}).status_code,302)
        app.refresh_from_db();self.assertEqual(app.basic['_nas_scope_v1']['status'],'needs_correction')
        self.assertEqual(self.client.post(route,{**data,'name':'非法修改创建人字段'}).status_code,403)
        self.client.force_login(self.actor)
        self.assertEqual(self.client.post(route,data).status_code,302)
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.post(route,{'action':'check_documents','review_note':'隔离补正后独立复核已核对'}).status_code,302)
        app.refresh_from_db();self.assertEqual(app.basic['_nas_scope_v1']['status'],'documents_checked')
        self.assertEqual(app.state,'draft');self.assertIsNone(app.approval_id)
        self.assertTrue(AuditEvent.objects.filter(actor=self.reviewer,operation='document.admission_return_for_correction').exists())
        DocumentAccessRule.objects.create(user=self.reviewer,occurrence=self.upload.occurrence,effect='deny',actions=['copy'],reason='撤权复核人',created_by=self.owner)
        self.assertEqual(self.client.get(route).status_code,403)

    def test_admission_other_user_and_cross_project_cannot_read_or_change(self):
        app=self.application();route=f'/suppliers/admissions/{app.pk}/'
        self.client.force_login(self.publisher)
        self.assertEqual(self.client.get(route).status_code,403)
        self.assertNotContains(self.client.get('/suppliers/admissions/'),app.name)
        self.client.force_login(self.actor)
        other=CaseCluster.objects.create(key='ISO-OTHER',name='另一隔离项目',kind='project')
        DocumentUpload.objects.filter(pk=self.upload.pk).update(cluster=other)
        self.assertEqual(self.client.post(route,{'action':'save','name':'不应写入'}).status_code,403)
        app.refresh_from_db();self.assertEqual(app.name,'隔离新主体申请')

    def test_pending_original_template_filters_candidates_and_records_return(self):
        payload={'sources':[{'path':self.upload.occurrence.original_path,'sha256':self.upload.sha256}],'package':'isolated','supplier_names':['隔离新主体申请'],'contract_codes':['ISOLATED-PENDING']}
        candidate=BusinessMasterCandidate.objects.create(source_key='b'*64,kind='contract',title='隔离待处理可见资料',payload=payload,snapshot_sha256=canonical_digest(payload))
        hidden={'sources':[{'path':'/unregistered/secret.xlsx','sha256':'f'*64}]}
        foreign=BusinessMasterCandidate.objects.create(source_key='c'*64,kind='contract',title='另一项目不可见标题',payload=hidden,snapshot_sha256=canonical_digest(hidden))
        response=self.client.get('/data/pending/')
        self.assertTemplateUsed(response,'workbench/intake_pending.html')
        self.assertContains(response,candidate.title);self.assertNotContains(response,foreign.title)
        count=BusinessMasterDecision.objects.count()
        self.assertEqual(self.client.post('/data/pending/contracts/',{'selected':[str(candidate.pk),str(foreign.pk)],'action':'return','note':'隔离批次必须原子拒绝越权'}).status_code,403)
        self.assertEqual(BusinessMasterDecision.objects.count(),count)
        self.assertEqual(self.client.post('/data/pending/contracts/',{'selected':[str(candidate.pk)],'action':'return','note':'隔离待补正原件，不做业务批准'}).status_code,302)
        self.assertTrue(BusinessMasterDecision.objects.filter(candidate=candidate,actor=self.actor,outcome='returned').exists())
        self.assertEqual(self.client.get(f'/business/master-data/{candidate.pk}/').status_code,200)
        DocumentAccessRule.objects.create(user=self.actor,occurrence=self.upload.occurrence,effect='deny',actions=['copy'],reason='队列附件撤权',created_by=self.owner)
        self.assertNotContains(self.client.get('/data/pending/'),candidate.title)
        self.assertEqual(self.client.get(f'/business/master-data/{candidate.pk}/').status_code,403)

    def test_reviewed_admission_edit_invalidates_review_and_self_review_is_rejected(self):
        app=self.application();route=f'/suppliers/admissions/{app.pk}/'
        data={'action':'request_review','name':app.name,'scope_uploads':[str(self.upload.pk)],'scope_reviewers':[str(self.reviewer.pk)],'internal_code_reason':'隔离资料说明'}
        self.client.post(route,data)
        self.assertEqual(self.client.post(route,{'action':'check_documents','review_note':'创建人不得独立复核本人'}).status_code,403)
        self.client.force_login(self.reviewer);self.client.post(route,{'action':'check_documents','review_note':'隔离资料完成独立核对'})
        app.refresh_from_db();self.assertIn('reviewed_data_sha256',app.basic['_nas_scope_v1'])
        self.client.force_login(self.actor);self.client.post(route,{**data,'action':'save','name':'隔离修改后须再次资料复核'})
        app.refresh_from_db();self.assertEqual(app.basic['_nas_scope_v1']['status'],'draft')
        self.assertNotIn('reviewed_data_sha256',app.basic['_nas_scope_v1'])
        self.client.post(route,{**data,'action':'submit'})
        app.refresh_from_db();self.assertEqual(app.state,'draft');self.assertIsNone(app.approval_id)

    def test_work_quantity_submission_and_independent_review_are_preserved(self):
        from backend.workbench.scoped_work import preview_upload
        from backend.settlement import services as formal
        from backend.pricing.contract_release import usable_publication
        self.reviewer.user_permissions.add(*Permission.objects.filter(codename='review_work_quantity'))
        preview=preview_upload(self.actor,self.agreement,str(self.upload.pk))
        pub=PricePublication.objects.filter(price__unit_price_raw='12.34').get()
        row=preview['rows'][0]
        work=formal.create_work_order(self.actor,self.agreement.pk,self.rule.pk,key='ISOLATED-INDEPENDENT',project_name='隔离工程量独立审核',work_date='2026-10-25',
            lines=[{'publication_id':str(pub.pk),'name':row['name'],'specification':row['specification'],'unit':row['unit'],'quantity':row['quantity'],'measurement_evidence_id':row['measurement_evidence_id'],'upload_evidence':row['upload_evidence']}],reason='隔离附件与价格依据核对完毕',idempotency_key=uuid.uuid4(),simulated_business=True)
        formal.transition_work(self.actor,work.pk,action='submitted',reason='隔离工单提交独立工程量审核',expected_state='draft',idempotency_key=uuid.uuid4())
        from django.core.exceptions import PermissionDenied,ValidationError
        with self.assertRaises((PermissionDenied,ValidationError)):
            formal.transition_work(self.actor,work.pk,action='quantity_accepted',reason='禁止本人审批本人工程量',expected_state='submitted',idempotency_key=uuid.uuid4())
        formal.transition_work(self.reviewer,work.pk,action='quantity_accepted',reason='隔离独立复核全部计量原件',expected_state='submitted',idempotency_key=uuid.uuid4())
        self.assertEqual(formal.state('work_order',work.pk),'quantity_accepted')

    def test_queue_posted_invalid_ids_and_foreign_supplier_target_do_not_write(self):
        count=BusinessMasterDecision.objects.count()
        response=self.client.post('/data/pending/contracts/',{'selected':['../../invalid'],'action':'return'})
        self.assertEqual(response.status_code,403)
        self.assertEqual(BusinessMasterDecision.objects.count(),count)
        self.assertTrue(AuditEvent.objects.filter(actor=self.actor,operation='document.workflow_denied').exists())

    def test_legacy_history_queue_scopes_counts_details_and_batch_disposition(self):
        from backend.suppliers.models import HistoricalContract
        files=[{'path':self.upload.occurrence.original_path,'sha256':self.upload.sha256,'extension':'.xlsx'}]
        allowed=HistoricalContract.objects.create(key='isolated-history-in-queue',title='隔离历史合同可处理',folder='隔离项目',kind='purchase',state='pending',sources=files,rule_version='fixture')
        hidden=HistoricalContract.objects.create(key='isolated-history-hidden',title='隔离历史秘密项目',folder='第二项目',kind='purchase',state='pending',sources=[{'path':'/different/other.xlsx','sha256':'f'*64}],rule_version='fixture')
        self.assertEqual(self.client.get('/data/pending/').context['history_open'],{'pending':1})
        self.assertContains(self.client.get('/suppliers/history/'),allowed.title)
        self.assertNotContains(self.client.get('/suppliers/history/'),hidden.title)
        self.assertContains(self.client.get(f'/suppliers/history/{allowed.pk}/'),allowed.title)
        self.assertEqual(self.client.get(f'/suppliers/history/{hidden.pk}/').status_code,403)
        payload={'action':'exclude','ids':[str(allowed.pk),str(hidden.pk)],'note':'隔离审查：不纳入历史合同范围'}
        self.assertEqual(self.client.post('/suppliers/history/',payload).status_code,403)
        allowed.refresh_from_db();self.assertEqual(allowed.state,'pending')
        payload['ids']=[str(allowed.pk)]
        self.assertEqual(self.client.post('/suppliers/history/',payload).status_code,302)
        allowed.refresh_from_db();self.assertEqual(allowed.state,'excluded')

    def test_admission_formal_submit_uses_configured_chain_and_fails_without_it(self):
        from django.contrib.auth.models import Group
        from backend.suppliers.lifecycle import PREQUAL_ITEMS
        from backend.suppliers.models import SupplierApprovalStep,SupplierApproval
        app=self.application();route=f'/suppliers/admissions/{app.pk}/'
        form={'action':'request_review','name':app.name,'scope_uploads':[str(self.upload.pk)],'scope_reviewers':[str(self.reviewer.pk)],
              'internal_code_reason':'隔离测试主体使用测试内部编码','categories':['03-01'],'risk_level':'low','conclusion':'trial','ex_type':'none','v_method':'visit'}
        for key,_,_ in PREQUAL_ITEMS:
            form['pq_'+key]='pass';form['pqe_'+key]='隔离夹具来源已逐项核验'
        self.assertEqual(self.client.post(route,form).status_code,302)
        self.client.force_login(self.reviewer)
        self.client.post(route,{'action':'check_documents','review_note':'隔离附件独立资料核验完成'})
        self.client.force_login(self.actor)
        form['action']='submit'
        self.assertContains(self.client.post(route,form,follow=True),'尚未按公司授权配置')
        app.refresh_from_db();self.assertIsNone(app.approval_id)
        # Explicit fixture configuration exercises the policy without changing live authorization or approving anyone.
        group=Group.objects.create(name='隔离测试虚拟授权岗位')
        SupplierApprovalStep.objects.create(matter='admission',order=1,label='隔离测试审批步骤',group=group,authority_reference='仅自动化测试，不是公司权限')
        self.assertEqual(self.client.post(route,form).status_code,302)
        app.refresh_from_db();self.assertEqual(app.state,'submitted')
        approval=SupplierApproval.objects.get(pk=app.approval_id)
        self.assertEqual(approval.state,'pending');self.assertFalse(approval.applied)

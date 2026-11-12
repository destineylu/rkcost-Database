"""Security acceptance with synthetic files and isolated in-memory database only."""
import hashlib
import io
import tempfile
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client, override_settings
from django.utils import timezone
from PIL import Image
from backend.core.models import SourceAsset,SourceOccurrence,SourceGrant,CaseCluster,AuditEvent,NativeExcelSource,NativeExcelPriceCandidate,PricePublication
from backend.core.document_models import DocumentAccessRule,DocumentUpload
from backend.workbench import document_access as access
from backend.workbench.document_uploads import stage,review
from backend.ingestion.unified_prices import unified_queryset

@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True,WORKBENCH_MODE='registry')
class DocumentPermissionTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.settings_override=override_settings(WORKBENCH_ROOT=self.root)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.admin=get_user_model().objects.create_superuser('permissions-admin',password='test-only-password')
        self.reader=get_user_model().objects.create_user('reader')
        self.restricted=get_user_model().objects.create_user('restricted')
        self.downloader=get_user_model().objects.create_user('downloader')
        self.uploader=get_user_model().objects.create_user('uploader')
        self.reviewer=get_user_model().objects.create_user('reviewer')
        self.outsider=get_user_model().objects.create_user('outsider')
        self.project=CaseCluster.objects.create(key='project-A',name='授权项目A',kind='project')
        self.other_project=CaseCluster.objects.create(key='project-B',name='保密项目B',kind='project')
        self.folder=self.root/'document-library'/'A'
        self.folder.mkdir(parents=True)
        self.occurrence=self.make_file(self.folder/'合同A.png',self.project,'a')
        other=self.root/'document-library'/'AB'
        other.mkdir()
        self.other=self.make_file(other/'合同B.png',self.other_project,'b')
        for user,actions in ((self.reader,['search','preview','copy']),(self.restricted,['search','preview']),
            (self.downloader,list(access.ACTIONS)),(self.uploader,['search','preview','upload']),(self.reviewer,['search','preview','review_upload'])):
            self.rule(user,actions,folder=str(self.folder))
        self.client.force_login(self.reader)

    def make_file(self,path,project,key):
        img=Image.new('RGB',(100,120),'white' if key=='a' else 'blue')
        img.save(path)
        data=path.read_bytes()
        asset=SourceAsset.objects.create(sha256=hashlib.sha256(data).hexdigest(),size_bytes=len(data),extension=path.suffix)
        return SourceOccurrence.objects.create(asset=asset,cluster=project,registry_namespace='synthetic',registry_id=key,original_path=str(path))

    def rule(self,user,actions,**scope):
        return DocumentAccessRule.objects.create(user=user,actions=actions,effect='allow',reason='测试授权',created_by=self.admin,**scope)

    def url(self,kind,occurrence=None):
        return '/file-library/'+str((occurrence or self.occurrence).pk)+'/'+kind+'/'

    def test_anonymous_and_unscoped_accounts_cannot_read(self):
        self.client.logout()
        for path in ('/file-library/',self.url('preview'),self.url('download'),'/contract-search/','/assistant/'):
            self.assertEqual(self.client.get(path).status_code,302,path)
        self.client.force_login(self.outsider)
        self.assertNotContains(self.client.get('/file-library/'),'合同A')
        for kind in ('preview','download','text','image'):
            self.assertEqual(self.client.get(self.url(kind)).status_code,403,kind)

    def test_project_and_folder_boundaries_no_parameter_bypass(self):
        response=self.client.get('/contract-search/?q=合同')
        self.assertContains(response,'合同A')
        self.assertNotContains(response,'合同B')
        self.assertEqual(self.client.get(self.url('preview',self.other)).status_code,403)
        self.assertFalse(access.allowed(self.reader,'search',self.other))
        self.rule(self.outsider,['search','preview'],cluster=self.project)
        self.assertTrue(access.allowed(self.outsider,'preview',self.occurrence))
        self.assertFalse(access.allowed(self.outsider,'preview',self.other))
        with self.assertRaises(ValidationError):
            self.rule(self.outsider,['preview'],folder=str(self.folder/'..'/'..'/'..'))

    def test_reader_preview_has_no_original_path_or_download(self):
        response=self.client.get(self.url('preview'))
        self.assertEqual(response.status_code,200)
        self.assertNotContains(response,str(self.folder))
        self.assertNotContains(response,'原件下载</a>')
        self.assertEqual(self.client.get(self.url('download')).status_code,403)
        self.assertEqual(self.client.get('/prices/unified/?export=xlsx').status_code,403)
        token=response.context['token']
        image=self.client.get(self.url('image'),{'token':token})
        self.assertEqual(image.status_code,200)
        payload=b''.join(image.streaming_content)
        self.assertTrue(payload.startswith(b'\x89PNG'))
        self.assertNotEqual(hashlib.sha256(payload).hexdigest(),self.occurrence.asset.sha256)
        self.assertEqual(image['Cache-Control'],'no-store, private')

    def test_confidential_preview_denies_text_ai_and_legacy_urls(self):
        self.client.force_login(self.restricted)
        self.assertEqual(self.client.get(self.url('preview')).status_code,200)
        self.assertEqual(self.client.get(self.url('text')).status_code,403)
        self.assertEqual(self.client.get(self.url('download')).status_code,403)
        for path in ('/assistant/','/suppliers/','/framework/','/analytics/','/analysis/'):
            self.assertEqual(self.client.get(path).status_code,403,path)
        self.assertFalse(access.allowed(self.restricted,'copy',self.occurrence))

    def test_downloader_gets_exact_verified_original_and_no_other_file(self):
        self.client.force_login(self.downloader)
        response=self.client.get(self.url('download'))
        self.assertEqual(response.status_code,200)
        self.assertEqual(hashlib.sha256(b''.join(response.streaming_content)).hexdigest(),self.occurrence.asset.sha256)
        self.assertEqual(self.client.get(self.url('download',self.other)).status_code,403)
        self.assertTrue(AuditEvent.objects.filter(actor=self.downloader,operation='document.download').exists())

    def test_deny_beats_user_group_and_legacy_read_grants(self):
        group=Group.objects.create(name='资料·测试查阅')
        self.outsider.groups.add(group)
        DocumentAccessRule.objects.create(group=group,folder=str(self.folder),actions=['preview'],effect='allow',reason='角色',created_by=self.admin)
        SourceGrant.objects.create(user=self.outsider,occurrence=self.occurrence)
        deny=self.rule(self.outsider,['preview'],occurrence=self.occurrence)
        deny.effect='deny'
        deny.save()
        self.assertFalse(access.allowed(self.outsider,'preview',self.occurrence))
        deny.revoked_at=timezone.now()
        deny.save()
        self.assertTrue(access.allowed(self.outsider,'preview',self.occurrence))
        self.assertFalse(access.allowed(self.outsider,'download',self.occurrence))

    def test_revoke_deactivate_group_change_invalidates_issued_token(self):
        response=self.client.get(self.url('preview'))
        token=response.context['token']
        rule=DocumentAccessRule.objects.filter(user=self.reader).get()
        rule.actions=['search','preview'] # preview still allowed; old token must expire
        rule.save()
        self.assertEqual(self.client.get(self.url('image'),{'token':token}).status_code,403)
        response=self.client.get(self.url('preview'))
        self.assertEqual(self.client.get(self.url('image'),{'token':response.context['token']}).status_code,200)
        self.reader.is_active=False
        self.reader.save()
        self.assertIn(self.client.get(self.url('preview')).status_code,(302,403))

    def test_preview_token_bound_to_user_session_and_expiry(self):
        token=self.client.get(self.url('preview')).context['token']
        other_client=Client()
        other_client.force_login(self.reader)
        self.assertEqual(other_client.get(self.url('image'),{'token':token}).status_code,403)
        with patch('django.core.signing.time.time',return_value=timezone.now().timestamp()+190):
            self.assertEqual(self.client.get(self.url('image'),{'token':token}).status_code,403)

    def test_upload_scope_quarantine_review_and_no_price_publication(self):
        data=io.BytesIO()
        Image.new('RGB',(80,80),'green').save(data,format='PNG')
        upload=SimpleUploadedFile('新合同.png',data.getvalue())
        before=SourceOccurrence.objects.count()
        with self.assertRaises(PermissionDenied):
            stage(self.uploader,upload,str(Path(self.other.original_path).parent))
        upload.seek(0)
        item=stage(self.uploader,upload,str(self.folder))
        self.assertEqual(SourceOccurrence.objects.count(),before)
        self.assertEqual(item.status,'pending')
        self.assertEqual(PricePublication.objects.count(),0)
        with self.assertRaises(PermissionDenied):
            review(self.uploader,item.pk,True,'自审')
        item=review(self.reviewer,item.pk,True,'来源及文件内容已核对')
        self.assertEqual(item.status,'approved')
        self.assertEqual(SourceOccurrence.objects.count(),before+1)
        self.assertEqual(PricePublication.objects.count(),0)
        self.assertEqual(Path(self.occurrence.original_path).read_bytes()[:4],b'\x89PNG')
        self.client.force_login(self.downloader)
        response=self.client.get(self.url('download',item.occurrence))
        self.assertEqual(response.status_code,200)
        self.assertEqual(hashlib.sha256(b''.join(response.streaming_content)).hexdigest(),item.sha256)
        with self.assertRaises(ValidationError):
            stage(self.uploader,SimpleUploadedFile('不同名.png',data.getvalue()),str(self.folder))

    def test_upload_rejects_active_files_size_spoofed_content_and_tampering(self):
        for name,data in [('假.pdf',b'not pdf'),('脚本.exe',b'MZ'),('活动.pdf',b'%PDF-1.4 /JavaScript'),('损坏.pdf',b'%PDF-1.4 invalid body')]:
            with self.assertRaises((ValidationError,ValueError)):
                stage(self.uploader,SimpleUploadedFile(name,data),str(self.folder))
        with self.assertRaises(ValidationError):
            stage(self.uploader,SimpleUploadedFile('大.pdf',b'x'*(40*1024*1024+1)),str(self.folder))
        data=io.BytesIO()
        Image.new('RGB',(30,30),'red').save(data,format='PNG')
        item=stage(self.uploader,SimpleUploadedFile('小图.png',data.getvalue()),str(self.folder))
        (self.root/'document-quarantine'/item.storage_key).write_bytes(b'tampered')
        with self.assertRaises(ValidationError):
            review(self.reviewer,item.pk,True,'核验')
        item.refresh_from_db()
        self.assertEqual(item.status,'pending')

    def test_admin_manage_bulk_revoke_effective_permissions_and_rk_guard(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get('/system/users/'),'用户与资料权限')
        response=self.client.get('/system/document-permissions/',{'user':self.reader.pk})
        self.assertContains(response,'在线预览')
        self.assertEqual(self.client.post('/system/document-permissions/',{
            'action':'grant','subjects':[self.reader.pk,self.outsider.pk],'scope':'file','occurrence_id':self.other.pk,
            'effect':'allow','actions':['search','preview'],'reason':'临时查阅'}).status_code,302)
        self.assertTrue(access.allowed(self.outsider,'preview',self.other))
        rules=list(DocumentAccessRule.objects.filter(user=self.outsider).values_list('pk',flat=True))
        self.assertEqual(self.client.post('/system/document-permissions/',{'action':'revoke','rules':rules}).status_code,302)
        self.assertFalse(access.allowed(self.outsider,'preview',self.other))
        rk=get_user_model().objects.create_superuser('RK',password='synthetic-only')
        response=self.client.post('/system/document-permissions/',{'action':'edit','user_id':rk.pk,'active':'no'})
        rk.refresh_from_db()
        self.assertTrue(rk.is_active)
        self.assertContains(response,'此入口不修改RK')
        self.assertTrue(AuditEvent.objects.filter(operation='document.rule_revoke').exists())

    def test_csrf_on_permission_mutation(self):
        client=Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post('/system/document-permissions/',{'action':'revoke','rules':[]}).status_code,403)

    def test_price_search_export_and_ai_are_scoped_before_union(self):
        from openpyxl import Workbook
        for occurrence in (self.occurrence,self.other):
            source=NativeExcelSource.objects.create(source_key=hashlib.sha256(str(occurrence.pk).encode()).hexdigest(),
                relative_path=Path(occurrence.original_path).name,original_root=str(Path(occurrence.original_path).parent),
                source_sha256=occurrence.asset.sha256,size_bytes=occurrence.asset.size_bytes,
                document_stage_candidate='QUOTATION',project_group_candidate=occurrence.cluster.name,business_directory='fixture',
                building_hint='A座',parser_version='FIXTURE',parsing_state='PARSED',findings={'synthetic':True})
            NativeExcelPriceCandidate.objects.create(source=source,worksheet='清单',source_row=2,table_header_row=1,
                item_name=occurrence.cluster.name+'清单',unit='m2',quantity_raw='2',unit_price_raw='10',amount_raw='20',
                recomputed_amount='20',amount_check='MONEY_MATCH',source_columns={'synthetic':True},
                price_stage_candidate='QUOTATION_UNCONFIRMED',row_fingerprint=source.source_key)
        codes=['view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']
        for user in (self.reader,self.restricted,self.downloader):
            user.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=codes))
        self.assertEqual(unified_queryset({},actor=self.outsider).count(),0)
        self.assertEqual(unified_queryset({},actor=self.reader).count(),1)
        self.assertEqual(unified_queryset({},actor=self.restricted).count(),0)
        self.assertEqual(unified_queryset({},actor=self.reader,access_action='export').count(),0)
        self.client.force_login(self.downloader)
        response=self.client.get('/prices/unified/?export=xlsx')
        self.assertEqual(response.status_code,200)
        from openpyxl import load_workbook
        rows=list(load_workbook(io.BytesIO(response.content)).active.values)
        self.assertIn('授权项目A',str(rows))
        self.assertNotIn('保密项目B',str(rows))
        from backend.assistant import tools
        ctx={'actor':self.downloader,'allowed_pdf':[],'files':None,'can_sql':True}
        result=tools.run('search_prices',ctx,{'q':'清单'})
        self.assertEqual(result['total'],1)
        with self.assertRaises(tools.ToolError):
            tools.run('sql_query',ctx,{'sql':'select * from core_sourceoccurrence'})
        self.assertEqual(tools.run('contracts',ctx,{'q':'合同'})['contracts'],[])
        self.assertEqual(len(tools.file_rows(ctx)),1)
        self.rule(self.downloader,['ai'],occurrence=self.occurrence).delete() # rule cleanup doesn't affect parent rule
        deny=DocumentAccessRule.objects.create(user=self.downloader,occurrence=self.occurrence,actions=['ai'],effect='deny',reason='撤销AI',created_by=self.admin)
        self.assertEqual(unified_queryset({},actor=self.downloader,access_action='ai').count(),0)
        self.assertEqual(len(tools.file_rows(ctx)),0)

    def test_project_upload_cannot_be_combined_with_other_project_directory(self):
        self.rule(self.outsider,['upload'],cluster=self.project)
        self.assertTrue(access.allowed(self.outsider,'upload',folder=str(self.folder),cluster_id=self.project.pk))
        self.assertFalse(access.allowed(self.outsider,'upload',folder=str(Path(self.other.original_path).parent),cluster_id=self.project.pk))

    def test_signed_preview_token_does_not_expose_session_cookie(self):
        from django.core import signing
        response=self.client.get(self.url('preview'))
        payload=signing.loads(response.context['token'],salt='document-preview-v1')
        self.assertNotEqual(payload['session'],self.client.session.session_key)
        self.assertEqual(len(payload['session']),64)

    def test_staged_preview_is_reviewer_only_and_watermarked(self):
        raw=io.BytesIO()
        Image.new('RGB',(25,25),'yellow').save(raw,format='PNG')
        item=stage(self.uploader,SimpleUploadedFile('待审核.png',raw.getvalue()),str(self.folder))
        self.client.force_login(self.restricted)
        path='/data/document-uploads/'+str(item.pk)+'/preview/'
        self.assertEqual(self.client.get(path).status_code,403)
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(path).status_code,200)
        response=self.client.get(path+'?image=1')
        self.assertEqual(response.status_code,200)
        self.assertNotEqual(hashlib.sha256(b''.join(response.streaming_content)).hexdigest(),item.sha256)

    def test_role_membership_removal_revokes_inherited_range_immediately(self):
        group=Group.objects.create(name='资料·普通查阅人员')
        self.outsider.groups.add(group)
        DocumentAccessRule.objects.create(group=group,occurrence=self.occurrence,actions=['search','preview'],
            effect='allow',reason='角色继承测试',created_by=self.admin)
        self.assertTrue(access.allowed(self.outsider,'preview',self.occurrence))
        self.outsider.groups.remove(group)
        self.assertFalse(access.allowed(self.outsider,'preview',self.occurrence))

    def test_ai_tool_loop_stores_revision_and_hides_answer_after_permission_change(self):
        from backend.assistant import agent
        from backend.core.models import AssistantTurn
        from tests.workbench.test_assistant import scripted
        codes=['view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']
        self.downloader.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=codes))
        call=scripted({'calls':[{'tool':'search_files','args':{'q':'合同'}}]},{'answer':'已按授权范围检索资料。'})
        turn=agent.ask(self.downloader,'检索我的合同资料',call=call)
        self.assertEqual(turn.status,'done')
        self.assertIn('合同A',call.sent[1][-1]['content'])
        self.assertNotIn('合同B',call.sent[1][-1]['content'])
        self.assertEqual(turn.progress['document_rights'],access.fingerprint(self.downloader))
        self.client.force_login(self.downloader)
        self.assertContains(self.client.get('/assistant/c/'+str(turn.conversation)+'/'),'已按授权范围检索资料。')
        deny=DocumentAccessRule.objects.create(user=self.downloader,occurrence=self.occurrence,actions=['ai'],effect='deny',reason='撤销AI',created_by=self.admin)
        self.assertEqual(self.client.get('/assistant/c/'+str(turn.conversation)+'/').status_code,403)
        response=self.client.get('/assistant/log/',{'turn':turn.pk})
        self.assertIn(response.status_code,(403,404))
        self.assertNotIn('已按授权范围检索资料。'.encode(),response.content)

    def test_ai_revocation_during_model_call_stops_final_answer(self):
        from backend.assistant import agent
        codes=['view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']
        self.downloader.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=codes))
        def model(messages,config,**kwargs):
            DocumentAccessRule.objects.create(user=self.downloader,occurrence=self.occurrence,actions=['ai'],effect='deny',reason='运行期间撤销',created_by=self.admin)
            return {'answer':'这段回答必须被停止返回'}, {'sent_chars':0}
        turn=agent.ask(self.downloader,'读取合同',call=model)
        self.assertEqual(turn.status,'failed')
        self.assertEqual(turn.answer,'')
        self.assertIn('授权已变化',turn.error)

    def test_system_admin_role_has_navigation_and_cannot_grant_superuser(self):
        self.client.force_login(self.admin)
        response=self.client.post('/system/document-permissions/',{'action':'role','user_id':self.outsider.pk,'role':'system_admin'})
        self.assertEqual(response.status_code,302)
        self.outsider.refresh_from_db()
        self.assertFalse(self.outsider.is_superuser)
        self.assertFalse(self.outsider.has_perm('core.publish_price'))
        self.client.force_login(self.outsider)
        self.assertContains(self.client.get('/system/users/'),'用户与资料权限')
        self.assertContains(self.client.get('/system/users/'),'系统管理')
        response=self.client.post('/system/document-permissions/',{'action':'role','user_id':self.reader.pk,'role':'system_admin'})
        self.assertEqual(response.status_code,403)

    def test_admin_creates_edits_and_disables_user_with_no_implicit_scope(self):
        self.client.force_login(self.admin)
        weak=self.client.post('/system/document-permissions/',{'action':'create','username':'new-account',
            'password1':'12345678','password2':'12345678'})
        self.assertEqual(weak.status_code,200)
        self.assertFalse(get_user_model().objects.filter(username='new-account').exists())
        response=self.client.post('/system/document-permissions/',{'action':'create','username':'new-account',
            'password1':'Only-Local-Auth!92','password2':'Only-Local-Auth!92'})
        self.assertEqual(response.status_code,302)
        user=get_user_model().objects.get(username='new-account')
        self.assertFalse(access.allowed(user,'search',self.occurrence))
        response=self.client.post('/system/document-permissions/',{'action':'edit','user_id':user.pk,
            'display_name':'新用户','email':'fixture@example.invalid','active':'no'})
        self.assertEqual(response.status_code,302)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertEqual(user.first_name,'新用户')

    def test_cad_archive_never_fall_back_to_original_for_preview(self):
        path=self.folder/'图纸.dwg'
        path.write_bytes(b'AC1015 synthetic CAD')
        data=path.read_bytes()
        asset=SourceAsset.objects.create(sha256=hashlib.sha256(data).hexdigest(),size_bytes=len(data),extension='.dwg')
        occurrence=SourceOccurrence.objects.create(asset=asset,registry_namespace='synthetic',registry_id='cad',original_path=str(path))
        response=self.client.get(self.url('preview',occurrence))
        self.assertEqual(response.status_code,422)
        self.assertNotIn(data,response.content)
        self.assertEqual(self.client.get(self.url('download',occurrence)).status_code,403)
        for suffix,content in (('.pdf',b'%PDF-1.4 invalid body'),('.docx',b'not a zip')):
            path=self.folder/('损坏文档'+suffix)
            path.write_bytes(content)
            asset=SourceAsset.objects.create(sha256=hashlib.sha256(content).hexdigest(),size_bytes=len(content),extension=suffix)
            item=SourceOccurrence.objects.create(asset=asset,registry_namespace='synthetic',registry_id=suffix,original_path=str(path))
            self.assertEqual(self.client.get(self.url('preview',item)).status_code,422)


@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True, WORKBENCH_MODE='registry')
class PersonnelInterfaceAndPasswordTests(TestCase):
    """Focused tests for the compact user picker and self-service account credentials."""

    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            'supervisor', password='Administration-2026!'
        )
        self.person = get_user_model().objects.create_user(
            'zhangsan', password='Initial-Password-2026!',
            first_name='张三', email='zhangsan@example.invalid',
        )

    def test_people_picker_hides_service_and_acceptance_users_without_deleting(self):
        system = get_user_model().objects.create_user('system-t06-registry-importer')
        simulated = get_user_model().objects.create_user('模拟-审核人员')
        fixture = get_user_model().objects.create_user('perm_90742b_reader')
        self.client.force_login(self.admin)
        response = self.client.get('/system/document-permissions/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'permission-grid--create')
        self.assertContains(response, 'permission-grid--people')
        self.assertContains(response, 'data-display-name="张三"')
        self.assertContains(response, '<option value="'+str(self.person.pk)+'"', html=False)
        for account in (system, simulated, fixture):
            self.assertContains(response, account.username)
            self.assertNotContains(response, '<option value="'+str(account.pk)+'"', html=False)
            self.assertTrue(get_user_model().objects.filter(pk=account.pk).exists())
        self.assertContains(response, '系统及测试账号（3 个')

    def test_user_can_change_own_password_and_remains_signed_in(self):
        self.client.force_login(self.person)
        self.assertEqual(self.client.get('/account/password/').status_code, 200)
        response = self.client.post('/account/password/', {
            'old_password': 'Initial-Password-2026!',
            'new_password1': 'Fresh-New-Password-2030!',
            'new_password2': 'Fresh-New-Password-2030!',
        })
        self.assertEqual(response.status_code, 302)
        self.person.refresh_from_db()
        self.assertTrue(self.person.check_password('Fresh-New-Password-2030!'))
        self.assertFalse(self.person.check_password('Initial-Password-2026!'))
        self.assertEqual(self.client.get('/account/password/').status_code, 200)
        event = AuditEvent.objects.get(actor=self.person, operation='system.self_password_change')
        self.assertNotIn('password', str(event.payload).lower())
        self.client.logout()
        self.assertFalse(self.client.login(username='zhangsan', password='Initial-Password-2026!'))
        self.assertTrue(self.client.login(username='zhangsan', password='Fresh-New-Password-2030!'))

    def test_wrong_old_password_or_weak_new_password_is_rejected(self):
        self.client.force_login(self.person)
        wrong = self.client.post('/account/password/', {
            'old_password': 'wrong-current-password',
            'new_password1': 'Fresh-New-Password-2030!',
            'new_password2': 'Fresh-New-Password-2030!',
        })
        self.assertEqual(wrong.status_code, 200)
        weak = self.client.post('/account/password/', {
            'old_password': 'Initial-Password-2026!',
            'new_password1': '12345678',
            'new_password2': '12345678',
        })
        self.assertEqual(weak.status_code, 200)
        self.person.refresh_from_db()
        self.assertTrue(self.person.check_password('Initial-Password-2026!'))
        self.assertFalse(AuditEvent.objects.filter(
            actor=self.person, operation='system.self_password_change'
        ).exists())

    def test_anonymous_password_change_redirects_to_login(self):
        self.assertEqual(self.client.get('/account/password/').status_code, 302)

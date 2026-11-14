import io,tempfile,uuid,hashlib
from pathlib import Path
from decimal import Decimal
from django.test import TestCase,override_settings,Client
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from backend.core.models import (NativeExcelSource,NativeExcelPriceCandidate,PricePublication,IntegrationReviewDecision,SystemConfiguration,AuditEvent)
from backend.quotation.models import QuoteDraft,QuoteLine
from backend.quotation import services as quotes
from backend.ingestion.unified_prices import unified_queryset
from backend.quotation.boq import rows_from_boq,import_rows
from backend.quotation.export import export_quote
from backend.ingestion.storage import IngestionError
from backend.suppliers.models import Supplier,SupplierProject,SupplierContract,SupplierQuoteSource,SupplierAccess
from openpyxl import Workbook,load_workbook


@override_settings(WORKBENCH_MODE='registry')
class FunctionIntegrationTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.override=override_settings(WORKBENCH_ROOT=self.root)
        self.override.enable();self.addCleanup(self.override.disable)
        self.actor=get_user_model().objects.create_superuser('integration-test',password='fixture-12345')
        self.client.login(username=self.actor.username,password='fixture-12345')
        self.source=NativeExcelSource.objects.create(source_key='b'*64,relative_path='RK-F-GC-2026-999-测试.xlsx',
            original_root=str(self.root),source_sha256='a'*64,size_bytes=1,document_stage_candidate='QUOTATION',
            project_group_candidate='合成工程',business_directory='合成',building_hint='A座',parser_version='FIXTURE',
            parsing_state='PARSED',findings={'synthetic':True})
        self.rows=[]
        for n,name,unit,price in [(1,'合成风机','m2','12.34'),(2,'合成阀门','台','100')]:
            self.rows.append(NativeExcelPriceCandidate.objects.create(source=self.source,worksheet='清单',source_row=n+1,
                table_header_row=1,item_name=name,specification='合成规格',unit=unit,quantity_raw='2',unit_price_raw=price,
                amount_raw=str(Decimal(price)*2),recomputed_amount=str(Decimal(price)*2),amount_check='MONEY_MATCH',
                source_columns={'name':1,'unit':2,'qty':3,'rate':4,'amount':5},price_stage_candidate='QUOTATION_UNCONFIRMED',
                row_fingerprint=str(n)*64))
        self.quote=quotes.create(self.actor,'合成报价工程')

    def selected(self,rows=None):
        return [unified_queryset({'kind':'NATIVE','record':str(r.pk)}).first() for r in (rows or self.rows)]

    def test_batch_manual_reference_idempotence_and_frozen_origin(self):
        token=str(uuid.uuid4());records=self.selected()
        quotes.reference_candidates(self.actor,self.quote.pk,1,records,token,True)
        quotes.reference_candidates(self.actor,self.quote.pk,1,records,token,True)
        self.quote.refresh_from_db();self.assertEqual(self.quote.lines.count(),2);self.assertEqual(self.quote.version,2)
        line=self.quote.lines.first();self.assertEqual(line.origin,'manual');self.assertIsNone(line.reference_id)
        self.assertEqual(line.reference_snapshot['status'],'USER_SELECTED_REFERENCE_UNAPPROVED')
        self.assertEqual(PricePublication.objects.count(),0)
        quotes.manual_update(self.actor,self.quote.pk,line.pk,2,name='人工调整项',specification='调整后的本次工艺',
            unit=line.reference_snapshot['unit'],quantity='4.5',unit_price='11',discipline='hvac',notes='本次人工调价依据')
        line.refresh_from_db();self.assertIn('reference_evidence',line.reference_snapshot)
        self.assertEqual(quotes.summary(self.quote)['total'],'49.50')
        self.rows[0].refresh_from_db();self.assertEqual(self.rows[0].unit_price_raw,'12.34')

    def test_candidate_cannot_enter_formal_reference_without_confirmation(self):
        with self.assertRaises(IngestionError):quotes.reference_candidates(self.actor,self.quote.pk,1,self.selected(),str(uuid.uuid4()),False)
        self.quote.refresh_from_db();self.assertEqual(self.quote.version,1);self.assertEqual(self.quote.lines.count(),0)
        with self.assertRaises(IngestionError):quotes.reference(self.actor,self.quote.pk,str(self.rows[0].pk),1)
        self.quote.refresh_from_db();self.assertEqual(self.quote.version,1)

    def test_quote_ownership_version_and_source_detail_template(self):
        other=get_user_model().objects.create_user('other',password='fixture-12345')
        self.client.force_login(other);self.assertEqual(self.client.get(f'/quotations/{self.quote.pk}/').status_code,404)
        self.client.force_login(self.actor)
        data={'selection':['NATIVE:'+str(r.pk) for r in self.rows],'version':'1','request_key':str(uuid.uuid4()),'reference_ack':'yes'}
        self.assertEqual(self.client.post(f'/quotations/{self.quote.pk}/reference-candidates/',data).status_code,302)
        self.assertEqual(self.client.get(f'/quotations/{self.quote.pk}/').status_code,200)
        with self.assertRaises(IngestionError):quotes.edit(self.actor,self.quote.pk,1,{})

    def test_tax_options_export_and_audit_history(self):
        quotes.manual_add(self.actor,self.quote.pk,1,name='手工清单',specification='规格',unit='m2',unit_price='12.34',quantity='4.5',discipline='hvac')
        self.quote.refresh_from_db()
        self.assertIsNone(quotes.pricing_summary(self.quote)['total'])
        quotes.configure(self.actor,self.quote.pk,2,tax_basis='add',tax_rate='6',measures_amount='0',notes='明确费用口径')
        self.quote.refresh_from_db();self.assertEqual(quotes.pricing_summary(self.quote)['total'],'58.86')
        book=load_workbook(io.BytesIO(export_quote(self.quote)),data_only=False)
        self.assertEqual(book['工程报价书']['H8'].value,'=ROUND(F8*G8,2)')
        values={row[0].value:row[7].value for row in list(book['工程报价书'].rows) if len(row)>=8}
        self.assertEqual(values['清单合计（数据库核算）'],55.53);self.assertEqual(values['报价总价'],58.86)
        self.assertEqual(book['编辑后重算']['B11'].value,'=SUM(B3:B7)+B10');self.assertEqual(book['编辑后重算']['B10'].value,'=ROUND((B3-B9+B4+B5+B6+B7)*B8/100,2)')
        self.assertEqual(self.client.get(f'/quotations/{self.quote.pk}/history/').status_code,200)
        self.assertGreaterEqual(AuditEvent.objects.filter(entity_id=self.quote.pk).count(),3)

    def test_unpriced_boq_import_order_replace_and_repeat(self):
        wb=Workbook();ws=wb.active;ws.append(['项目名称','单位','工程量','规格型号']);ws.append(['第一项','m2',3.5,'原规格一']);ws.append(['第二项','台',2,'原规格二'])
        path=self.root/'boq.xlsx';wb.save(path);rows,issues=rows_from_boq(path)
        self.assertEqual(issues,[]);self.assertEqual([r['name'] for r in rows],['第一项','第二项'])
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        import_rows(self.actor,self.quote.pk,1,rows,sha256=digest,original_name='boq.xlsx',storage_path=str(path))
        self.quote.refresh_from_db();self.assertEqual(quotes.summary(self.quote)['pending'],2)
        import_rows(self.actor,self.quote.pk,2,rows,sha256=digest,original_name='boq.xlsx',storage_path=str(path))
        self.assertEqual(self.quote.lines.count(),2)
        line=self.quote.lines.order_by('created_at','id').first()
        self.assertEqual(line.reference_snapshot['name'],'第一项',list(self.quote.lines.values('created_at','reference_snapshot')))
        quotes.reference_candidates(self.actor,self.quote.pk,3,self.selected([self.rows[0]]),str(uuid.uuid4()),True,replace_line=str(line.pk))
        line.refresh_from_db();self.assertEqual(line.quantity,'3.5');self.assertEqual(line.reference_snapshot['specification'],'原规格一')
        self.assertEqual(line.reference_snapshot['unit_price'],'12.34')

    def supplier_fixture(self):
        project=SupplierProject.objects.create(project_code='P1',name='合成项目')
        a=Supplier.objects.create(supplier_code='A1',name='供应商A');b=Supplier.objects.create(supplier_code='B1',name='供应商B')
        contract=SupplierContract.objects.create(contract_number='C1',title='合成合同',supplier=a,project=project,base_amount='1000')
        source=SupplierQuoteSource(excel_source_id='NATIVE:'+str(self.source.pk),supplier=a,project=project,contract=contract)
        source.full_clean();source.save()
        return a,b,contract

    def test_supplier_contract_roundtrip_and_vendor_isolation(self):
        a,b,contract=self.supplier_fixture()
        self.assertContains(self.client.get(f'/suppliers/contracts/{contract.pk}/'),'查看本合同关联价格与版本')
        self.assertContains(self.client.get(f'/prices/unified/NATIVE/{self.rows[0].pk}/'),'返回合同C1')
        vendor=get_user_model().objects.create_user('vendor-a',password='fixture-12345')
        vendor.user_permissions.add(Permission.objects.get(content_type__app_label='suppliers',codename='view_supplier'))
        SupplierAccess.objects.create(user=vendor,supplier=a);self.client.force_login(vendor)
        self.assertEqual(self.client.get(f'/suppliers/{b.pk}/').status_code,404)
        self.assertContains(self.client.get(f'/suppliers/{a.pk}/prices/?contract={contract.pk}'),'合成风机')
        self.assertEqual(self.client.get('/prices/unified/').status_code,403)
        self.assertNotContains(self.client.get('/suppliers/'),'供应商B')

    def test_technical_review_is_append_only_and_not_price_approval(self):
        from backend.workbench.integration_review import review_snapshot,decide
        from backend.core.validation import canonical_digest
        key='NATIVE:'+str(self.source.pk);snapshot=review_snapshot(self.actor,key,None);token=str(uuid.uuid4())
        first=decide(self.actor,key,canonical_digest(snapshot),'TECHNICALLY_CHECKED','合成数据技术核对完成，仍需业务确认',token,None)
        again=decide(self.actor,key,canonical_digest(snapshot),'TECHNICALLY_CHECKED','合成数据技术核对完成，仍需业务确认',token,None)
        self.assertEqual(first.pk,again.pk);self.assertEqual(IntegrationReviewDecision.objects.count(),1)
        self.assertEqual(PricePublication.objects.count(),0)
        self.assertEqual(self.client.get('/review-center/').status_code,200)
        first.note='覆盖审核';self.assertRaises(ValidationError,first.save)

    def test_settings_admin_and_parameters_are_real(self):
        data={'action':'save','version':'1','upload_batch_limit':'2','upload_file_mb':'1',
              'new_label':'fixture','new_endpoint':'https://example.invalid/v1','new_model':'fixture','new_key_env':'FIXTURE_API_KEY','quote_template_title':'合成报价模板'}
        self.assertEqual(self.client.post('/system/settings/',data).status_code,200)
        config=SystemConfiguration.objects.get();self.assertFalse(config.values['ai_inference_enabled'])
        self.assertEqual(config.values['upload_batch_limit'],2)
        ordinary=get_user_model().objects.create_user('ordinary',password='fixture-12345');self.client.force_login(ordinary)
        for url in ['/system/settings/','/system/users/','/system/audit/']:
            self.assertEqual(self.client.get(url).status_code,403)
        self.assertEqual(self.client.post(f'/review-center/NATIVE:{self.source.pk}/',{}).status_code,403)

    def test_framework_demo_saved_preview_is_session_owned_and_not_formal(self):
        response=self.client.post('/demo/framework/work-order/',{'work_date':'2026-10-01','price_code':'1.1','quantity_raw':'2.5','unit_raw':'m²'})
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.client.get(response.url).status_code,200)
        self.assertEqual(self.client.get(response.url+'&export=xlsx').status_code,200)
        separate=Client();separate.force_login(self.actor);self.assertEqual(separate.get(response.url).status_code,404)
        from backend.core.models import WorkOrder,SettlementDraft
        self.assertEqual(WorkOrder.objects.count(),0);self.assertEqual(SettlementDraft.objects.count(),0)

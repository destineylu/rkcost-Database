"""Integration QA only. All example data and users rolled back in one DB txn."""
import os,sys,uuid,io,json
from decimal import Decimal
from pathlib import Path
from datetime import date
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import django;django.setup()
from django.db import transaction
from django.test import Client
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from backend.suppliers.models import Supplier,SupplierProject,SupplierContract,ContractAdjustment,SupplierQuoteSource,SupplierChangeLog
from backend.suppliers.services import effective_contracts,dashboard_stats
from backend.core.models import ExcelPriceIntake
from backend.quotation.models import QuoteDraft,QuoteLine

def main():
    user=get_user_model().objects.get(username='RK')
    before=(Supplier.objects.count(),SupplierProject.objects.count(),SupplierContract.objects.count(),
            ContractAdjustment.objects.count(),SupplierQuoteSource.objects.count(),
            QuoteDraft.objects.count(),QuoteLine.objects.count(),ExcelPriceIntake.objects.count())
    client=Client(HTTP_HOST='127.0.0.1:8875');client.force_login(user)
    with transaction.atomic():
        supplier={'supplier_code':'TEST-S-001','name':'测试专用建筑供应商','unified_credit_code':'','business_category':'engineering','region':'北京',
                  'contact_name':'测试管理员','contact_phone':'','is_active':'on','notes':'只用于回滚测试'}
        response=client.post('/suppliers/new/supplier/',supplier);assert response.status_code==302,(response.status_code,response.content[:300])
        s=Supplier.objects.get(supplier_code='TEST-S-001')
        project={'project_code':'TEST-P-001','name':'测试写字楼改造','region':'北京','project_type':'office',
                  'business_category':'engineering','notes':'只用于回滚测试'}
        response=client.post('/suppliers/new/project/',project);assert response.status_code==302,(response.status_code,response.content[:300])
        p=SupplierProject.objects.get(project_code='TEST-P-001')
        def contract(code,amount,state,status,year):
            data={'contract_number':code,'title':'测试合同','supplier':str(s.pk),'project':str(p.pk),
                 'signed_date':f'{year}-01-16','base_amount':amount,'record_state':state,
                 'lifecycle':status,'business_category':'engineering',
                 'evidence_reference':'TEST-ONLY-ROLLBACK-DOCUMENT-REF','notes':'TEST'}
            r=client.post('/suppliers/new/contract/',data)
            assert r.status_code==302,(r.status_code,r.content[:600])
            return SupplierContract.objects.get(contract_number=code)
        c1=contract('TEST-C-001','100000.00','verified','executing',2025)
        c2=contract('TEST-C-002','5000.00','verified','completed',2026)
        ignored_draft=contract('TEST-C-003','9999999','draft','executing',2025)
        ignored_void=contract('TEST-C-004','35000','void','completed',2025)
        def amendment(number,delta,state):
            data={'contract':str(c1.pk),'adjustment_number':number,'effective_date':'2025-04-20',
                  'amount_delta':delta,'record_state':state,'evidence_reference':'TEST-ONLY-ROLLBACK-ADJUSTMENT','notes':'TEST'}
            r=client.post('/suppliers/new/adjustment/',data)
            assert r.status_code==302,(r.status_code,r.content[:500])
            return ContractAdjustment.objects.get(adjustment_number=number)
        amendment('TEST-ADD-001','20000.00','verified')
        amendment('TEST-DED-002','-5000.00','verified')
        amendment('TEST-UNVERIFIED','900000.00','draft')
        # Negative effective contract value cannot be confirmed.
        excessive=client.post('/suppliers/new/adjustment/',{'contract':str(c1.pk),
            'adjustment_number':'TEST-INVALID-NEGATIVE','effective_date':'2025-04-21',
            'amount_delta':'-9999999.00','record_state':'verified',
            'evidence_reference':'TEST-ONLY-NOT-A-REAL-DOCUMENT','notes':'TEST'})
        assert excessive.status_code==200
        assert not ContractAdjustment.objects.filter(adjustment_number='TEST-INVALID-NEGATIVE').exists()
        r=client.post('/suppliers/new/quotation/',{'excel_source_id':'F0146','supplier':str(s.pk),
                  'project':str(p.pk),'price_stage':'quotation','notes':'TEST'})
        assert r.status_code==302,(r.status_code,r.content[:500])
        assert SupplierQuoteSource.objects.filter(supplier=s).count()==1
        all_=dashboard_stats(effective_contracts())
        print('MEASURES',all_)
        assert all_['contract_count']==2 and all_['total_amount']==Decimal('120000.00')
        assert all_['executing']==1 and all_['completed']==1 and all_['project_count']==1
        quarterly=dashboard_stats(effective_contracts(),period='quarter')
        assert [x['year'] for x in quarterly['trend']]==['2025 Q1','2026 Q1']
        scoped=dashboard_stats(effective_contracts({'year':2025,'region':'北京','category':'engineering','project_type':'office'}))
        assert scoped['contract_count']==1 and scoped['total_amount']==Decimal('115000.00')
        other=dashboard_stats(effective_contracts({'year':2026,'region':'北京'}))
        assert other['contract_count']==1 and other['total_amount']==Decimal('5000.00')
        assert dashboard_stats(effective_contracts({'region':'上海'}))['contract_count']==0
        paths=['/suppliers/','/suppliers/?year=2025&category=engineering&region=%E5%8C%97%E4%BA%AC&project_type=office',
               '/suppliers/'+str(s.pk)+'/','/suppliers/contracts/','/suppliers/contracts/?show=draft',
               '/suppliers/contracts/'+str(c1.pk)+'/','/suppliers/new/quotation/','/suppliers/ledger/']
        for path in paths:
            res=client.get(path);print('PAGE',path,res.status_code,len(res.content));assert res.status_code==200,(path,res.content[:300])
        content=client.get('/suppliers/'+str(s.pk)+'/').content.decode('utf8')
        assert 'F0146' in content and '查看原Excel价格' in content
        assert '120000.00' in content or '120,000.00' in content
        # An edit to a verified contract's recorded amount must be refused.
        update={'contract_number':c1.contract_number,'title':'被误修改的合同','supplier':str(s.pk),'project':str(p.pk),
                'signed_date':'2025-01-16','base_amount':'1','record_state':'verified',
                'lifecycle':'executing','business_category':'engineering',
                'evidence_reference':c1.evidence_reference,'notes':'TEST'}
        rejected=client.post('/suppliers/edit/contract/'+str(c1.pk)+'/',update)
        assert rejected.status_code==200
        c1.refresh_from_db()
        assert c1.base_amount==Decimal('100000.00')
        # CSV bulk import must default contracts to draft, not trust claimed verified.
        csv_text='合同编号,合同名称,供应商编号,项目编号,签订日期,合同金额,业务类别,合同状态,来源依据\nTEST-C-005,批量导入测试,TEST-S-001,TEST-P-001,2025-03-12,1200,engineering,completed,MOCK-REF\n'
        uploaded=SimpleUploadedFile('contract.csv',csv_text.encode('utf-8-sig'),content_type='text/csv')
        imported=client.post('/suppliers/ledger/',{'action':'business','kind':'contract','file':uploaded})
        assert imported.status_code==302
        c5=SupplierContract.objects.get(contract_number='TEST-C-005')
        assert c5.record_state=='draft'
        assert dashboard_stats(effective_contracts())['contract_count']==2
        # Unauthorized user must not even read supplier pages.
        outsider=get_user_model().objects.create_user(username='supplier_test_'+uuid.uuid4().hex[:10],password='testonly')
        alien=Client(HTTP_HOST='127.0.0.1:8875');alien.force_login(outsider)
        assert alien.get('/suppliers/').status_code==403
        assert alien.post('/suppliers/new/supplier/',supplier).status_code==403
        print('ALL_SUPPLIER_CONTRACT_TRENDS_AND_IMPORT_CHECKS_PASS')
        transaction.set_rollback(True)
    after=(Supplier.objects.count(),SupplierProject.objects.count(),SupplierContract.objects.count(),
            ContractAdjustment.objects.count(),SupplierQuoteSource.objects.count(),
            QuoteDraft.objects.count(),QuoteLine.objects.count(),ExcelPriceIntake.objects.count())
    print('DB_BEFORE',before,'DB_AFTER',after)
    assert before==after
    print('TEST_DATA_FULLY_ROLLED_BACK')
if __name__=='__main__':main()

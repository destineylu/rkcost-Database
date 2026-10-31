from django import forms
from .models import Supplier,SupplierProject,SupplierContract,ContractAdjustment,SupplierQuoteSource

class SupplierForm(forms.ModelForm):
    class Meta:
        model=Supplier
        fields=('supplier_code','name','unified_credit_code','business_category','region',
                'contact_name','contact_phone','is_active','notes')

class ProjectForm(forms.ModelForm):
    class Meta:
        model=SupplierProject
        fields=('project_code','name','region','project_type','business_category','notes')

class ContractForm(forms.ModelForm):
    class Meta:
        model=SupplierContract
        fields=('contract_number','title','supplier','project','signed_date','base_amount',
                'record_state','lifecycle','business_category','evidence_reference','notes')
        widgets={'signed_date':forms.DateInput(attrs={'type':'date'})}

class AdjustmentForm(forms.ModelForm):
    class Meta:
        model=ContractAdjustment
        fields=('contract','adjustment_number','effective_date','amount_delta','record_state',
                'evidence_reference','notes')
        widgets={'effective_date':forms.DateInput(attrs={'type':'date'})}

class QuotationSourceForm(forms.ModelForm):
    class Meta:
        model=SupplierQuoteSource
        fields=('excel_source_id','supplier','project','contract','price_stage','confirmation_state','notes')
        labels={'excel_source_id':'来源编号（旧Excel编号、NATIVE:UUID或PDF:SHA256）','confirmation_state':'来源归属确认状态（不批准价格）'}

FORMS={
    'supplier':(Supplier,SupplierForm,'供应商档案'),
    'project':(SupplierProject,ProjectForm,'合作项目'),
    'contract':(SupplierContract,ContractForm,'主合同台账'),
    'adjustment':(ContractAdjustment,AdjustmentForm,'补充协议金额调整'),
    'quotation':(SupplierQuoteSource,QuotationSourceForm,'Excel历史报价来源关联')
}

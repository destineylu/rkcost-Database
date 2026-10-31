from django import forms
from .templatetags.business_labels import LABELS as STAGE_LABELS
from django.contrib.auth import get_user_model
from backend.suppliers.models import SupplierContract
from backend.core.models import NativeExcelSource,ContractVersion,RuleVersion,STAGES

class AuthorityForm(forms.Form):
    ledger=forms.ModelChoiceField(label='已业务确认的主合同',queryset=SupplierContract.objects.none())
    source=forms.ModelChoiceField(label='已确认归属的Excel来源',queryset=NativeExcelSource.objects.none())
    name=forms.CharField(label='协议或合同名称',max_length=500)
    framework=forms.BooleanField(label='本次建立框架协议版本',required=False)
    primary_file=forms.ChoiceField(label='已核查签署依据原件')
    proof_kind=forms.ChoiceField(label='具体依据位置类型',choices=[('','请按原件选择'),('body','Word段落'),('excel','Excel单元格'),('pdf','PDF页码')])
    proof_position=forms.CharField(label='依据位置（段落如p:12、单元格如A1:F8、页码如3）')
    worksheet=forms.CharField(label='工作表（仅Excel依据填写）',required=False)
    scope=forms.CharField(label='确认的适用工程范围',widget=forms.Textarea)
    validity_from=forms.DateField(label='有效开始日期',widget=forms.DateInput(attrs={'type':'date'}))
    validity_to=forms.DateField(label='有效结束日期',widget=forms.DateInput(attrs={'type':'date'}))
    tax_basis=forms.ChoiceField(label='单价税费口径',choices=[('','请按原件选择'),('included','已含税'),('excluded','未含税')])
    supply_mode=forms.ChoiceField(label='供料约定',choices=[('','请按原件选择'),('contractor_supplied','承包方供料'),('owner_supplied','甲方供料'),('mixed','混合供料')])
    measurement_basis=forms.CharField(label='确认的计量规则',max_length=100)
    expected_version=forms.UUIDField(label='被补充的原协议版本（仅修订时填写）',required=False)
    grant_users=forms.ModelMultipleChoiceField(label='明确授予本资料包原件审核权的人员（含本人及后续审核人）',queryset=get_user_model().objects.none())
    reason=forms.CharField(label='签署、归属、适用期及口径的确认依据',widget=forms.Textarea)
    checked=forms.BooleanField(label='本人有权确认，已核查签署原件与本次全部业务口径；此操作不批准任何单价')
    def __init__(self,*args,**kwargs):
        ledger=kwargs.pop('ledger',None);files=kwargs.pop('files',[]);super().__init__(*args,**kwargs)
        self.fields['ledger'].queryset=SupplierContract.objects.filter(record_state='verified')
        self.fields['source'].queryset=NativeExcelSource.objects.filter(pk__in=[s['native_id'] for s in files if s.get('native_id')])
        self.fields['source'].label_from_instance=lambda source:source.relative_path
        self.fields['primary_file'].choices=[(str(i),s['path']) for i,s in enumerate(files)]
        self.fields['grant_users'].queryset=get_user_model().objects.filter(is_active=True).exclude(username__startswith='system-')

class RuleForm(forms.Form):
    tax_mode=forms.ChoiceField(label='约定税费方式',choices=[('','请明确选择约定方式'),('add','未税单价，明确另计税费'),('included','单价已含税，不再另计')])
    tax_rate=forms.CharField(label='另计税率百分数（已含税时明确填0）')
    measurement_basis=forms.CharField(label='约定计量规则（与正式单价一致）',max_length=100)
    rounding=forms.ChoiceField(label='逐行合价到分、税费到分的约定舍入',choices=[('','请明确选择原件约定'),('ROUND_HALF_UP','四舍五入'),('ROUND_HALF_EVEN','银行家舍入')])
    rate_factor=forms.CharField(label='约定单价调整系数（无调整明确填1）')
    fixed_adjustment=forms.CharField(label='每个工单约定固定调整金额（无调整明确填0，减项填负数）')
    scope=forms.CharField(label='适用工程范围',widget=forms.Textarea)
    evidence_id=forms.UUIDField(label='计量、调整、税费规则的具体原件依据编号')
    reason=forms.CharField(label='逐项规则及无调整约定的原件依据说明',widget=forms.Textarea)
    request_key=forms.UUIDField(widget=forms.HiddenInput)

class SubmissionForm(forms.Form):
    stage=forms.ChoiceField(label='本次集中审核的业务价格阶段',choices=[('','请明确选择本次阶段')]+[(key,STAGE_LABELS.get(key,label)) for key,label in STAGES])
    business_date=forms.DateField(label='价格业务日期',widget=forms.DateInput(attrs={'type':'date'}))
    reason=forms.CharField(label='来源及本批次核查依据',widget=forms.Textarea)
    checked=forms.BooleanField(label='本人已核对原件与本次合同、阶段、税费及计量口径，提交独立审核')
    request_key=forms.UUIDField(widget=forms.HiddenInput)

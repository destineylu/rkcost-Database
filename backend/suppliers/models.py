import uuid
from decimal import Decimal
from django.db import models
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.conf import settings

CATEGORIES=[('maintenance','运维维护'),('renovation','装修改造'),('engineering','工程施工'),
            ('equipment','设备材料'),('services','服务采购'),('other','其他')]
PROJECT_TYPES=[('office','写字楼'),('commercial','商业'),('industrial','工业'),('public','公共建筑'),('other','其他')]
DOCUMENT_STATES=[('draft','待核实'),('verified','已核实'),('void','已作废')]
LIFECYCLE=[('not_started','尚未开始'),('executing','执行中'),('completed','已完成')]
QUOTATION_STAGES=[('quotation','供应商报价'),('budget','预算参考'),('unknown','阶段待核')]

class Supplier(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    supplier_code=models.CharField(max_length=60,unique=True)
    name=models.CharField(max_length=200)
    unified_credit_code=models.CharField(max_length=18,blank=True)
    business_category=models.CharField(max_length=25,choices=CATEGORIES,default='other')
    region=models.CharField(max_length=120,blank=True)
    contact_name=models.CharField(max_length=100,blank=True)
    contact_phone=models.CharField(max_length=80,blank=True)
    is_active=models.BooleanField(default=True)
    notes=models.TextField(blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['name','supplier_code']
        constraints=[models.UniqueConstraint(fields=['unified_credit_code'],condition=~Q(unified_credit_code=''),name='supplier_unified_credit_unique')]
    def __str__(self):return f'{self.name} ({self.supplier_code})'

class SupplierProject(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    project_code=models.CharField(max_length=80,unique=True)
    name=models.CharField(max_length=250)
    region=models.CharField(max_length=120,blank=True)
    project_type=models.CharField(max_length=25,choices=PROJECT_TYPES,default='office')
    business_category=models.CharField(max_length=25,choices=CATEGORIES,default='other')
    notes=models.TextField(blank=True)
    class Meta: ordering=['project_code']
    def __str__(self):return f'{self.project_code} · {self.name}'

class SupplierContract(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    contract_number=models.CharField(max_length=120,unique=True)
    title=models.CharField(max_length=250)
    supplier=models.ForeignKey(Supplier,on_delete=models.PROTECT,related_name='contracts')
    project=models.ForeignKey(SupplierProject,on_delete=models.PROTECT,related_name='supplier_contracts')
    signed_date=models.DateField(null=True,blank=True)
    base_amount=models.DecimalField(max_digits=20,decimal_places=2)
    currency=models.CharField(max_length=3,default='CNY')
    record_state=models.CharField(max_length=12,choices=DOCUMENT_STATES,default='draft')
    lifecycle=models.CharField(max_length=20,choices=LIFECYCLE,default='not_started')
    business_category=models.CharField(max_length=25,choices=CATEGORIES,default='other')
    evidence_reference=models.CharField(max_length=500,blank=True)
    notes=models.TextField(blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=['-signed_date','contract_number']
        constraints=[
            models.CheckConstraint(condition=Q(base_amount__gte=0),name='supplier_contract_amount_nonnegative'),
            models.CheckConstraint(condition=~Q(record_state='verified')|Q(signed_date__isnull=False),name='supplier_verified_signed_date_required'),
            models.CheckConstraint(condition=~Q(record_state='verified')|~Q(evidence_reference=''),name='supplier_verified_evidence_required'),
            models.CheckConstraint(condition=Q(currency='CNY'),name='supplier_contract_cny_only')
        ]
    def clean(self):
        if self.record_state=='verified' and len(self.evidence_reference.strip())<8:
            raise ValidationError('确认合同需要填写可追溯的签署依据或档案编号，不可凭空确认。')
    def __str__(self):return self.contract_number

class ContractAdjustment(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    contract=models.ForeignKey(SupplierContract,on_delete=models.PROTECT,related_name='adjustments')
    adjustment_number=models.CharField(max_length=120)
    effective_date=models.DateField(null=True,blank=True)
    amount_delta=models.DecimalField(max_digits=20,decimal_places=2)
    record_state=models.CharField(max_length=12,choices=DOCUMENT_STATES,default='draft')
    evidence_reference=models.CharField(max_length=500,blank=True)
    notes=models.TextField(blank=True)
    class Meta:
        ordering=['effective_date','adjustment_number']
        constraints=[
            models.UniqueConstraint(fields=['contract','adjustment_number'],name='supplier_adjustment_unique_number'),
            models.CheckConstraint(condition=~Q(record_state='verified')|Q(effective_date__isnull=False),name='supplier_adjustment_date_required'),
            models.CheckConstraint(condition=~Q(record_state='verified')|~Q(evidence_reference=''),name='supplier_adjustment_evidence_required')
        ]
    def clean(self):
        if self.record_state=='verified':
            if not self.contract_id or self.contract.record_state!='verified':
                raise ValidationError('只有已核实的有效主合同才能确认金额变更。')
            if len(self.evidence_reference.strip())<8:
                raise ValidationError('确认补充协议必须填写依据编号及原件位置。')
        if self.contract_id and self.contract.record_state=='verified':
            # Verify the complete prospective set after an amendment is added,
            # confirmed or voided: the net active contract must not be negative.
            other=self.contract.adjustments.filter(record_state='verified').exclude(pk=self.pk)
            amount=sum((a.amount_delta for a in other),Decimal('0.00'))
            amount+=self.amount_delta if self.record_state=='verified' else Decimal('0.00')
            if self.contract.base_amount+amount<0:
                raise ValidationError('有效补充协议净额不可使合同总额为负数。')
    def __str__(self):return self.adjustment_number

class SupplierQuoteSource(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    excel_source_id=models.CharField(max_length=120,unique=True)
    supplier=models.ForeignKey(Supplier,on_delete=models.PROTECT,related_name='quotation_sources')
    project=models.ForeignKey(SupplierProject,on_delete=models.PROTECT,null=True,blank=True,related_name='quotation_sources')
    price_stage=models.CharField(max_length=20,choices=QUOTATION_STAGES,default='unknown')
    notes=models.TextField(blank=True)
    contract=models.ForeignKey(SupplierContract,on_delete=models.PROTECT,null=True,blank=True,related_name='price_sources')
    confirmation_state=models.CharField(max_length=12,choices=[('candidate','候选关联'),('confirmed','人工确认来源归属')],default='candidate')
    class Meta:ordering=['excel_source_id']
    def clean(self):
        from backend.core.models import ExcelPriceIntake,NativeExcelSource,MachinePriceIntake
        key=self.excel_source_id
        try:
            valid=(NativeExcelSource.objects.filter(pk=key[7:]).exists() if key.startswith('NATIVE:') else
                   MachinePriceIntake.objects.filter(source_sha256=key[4:]).exists() if key.startswith('PDF:') else
                   ExcelPriceIntake.objects.filter(source_id=key).exists())
        except (ValueError,ValidationError):valid=False
        if not valid:raise ValidationError('不存在该价格来源编号。旧Excel使用原编号；新Excel使用NATIVE:来源UUID；PDF使用PDF:SHA256。')
        if self.contract_id and (self.contract.supplier_id!=self.supplier_id or
             (self.project_id and self.contract.project_id!=self.project_id)):
            raise ValidationError('来源关联的供应商、项目必须与所选合同一致。')
    def __str__(self):return self.excel_source_id

class SupplierChangeLog(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    created_at=models.DateTimeField(auto_now_add=True)
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    action=models.CharField(max_length=80)
    object_type=models.CharField(max_length=80)
    object_id=models.UUIDField()
    snapshot=models.JSONField(default=dict)
    class Meta:ordering=['-created_at']


class SupplierAccess(models.Model):
    """Explicit restricted supplier identities; internal module permissions stay intact."""
    user=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='supplier_scopes')
    supplier=models.ForeignKey(Supplier,on_delete=models.PROTECT,related_name='access_grants')
    class Meta:
        constraints=[models.UniqueConstraint(fields=['user','supplier'],name='supplier_user_scope_unique')]


class BusinessMasterCandidate(models.Model):
    """Staging only: extracted fields never create a signed contract or supplier."""
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    source_key=models.CharField(max_length=64,unique=True)
    kind=models.CharField(max_length=20,choices=[('contract','合同资料包'),('supplier','供应商名称')])
    title=models.CharField(max_length=500)
    payload=models.JSONField(default=dict)
    snapshot_sha256=models.CharField(max_length=64)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        permissions=[('review_business_master','Review and confirm evidence-backed business master data')]
    def save(self,*args,**kwargs):
        from backend.core.validation import canonical_digest
        if self.snapshot_sha256!=canonical_digest(self.payload):raise ValidationError('候选快照指纹不一致')
        if not self._state.adding:raise ValidationError('原始候选不可覆盖，修改请追加审核记录')
        self.full_clean();return super().save(*args,**kwargs)
    def delete(self,*args,**kwargs):raise ValidationError('原始候选证据不可删除')


class BusinessMasterDecision(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    candidate=models.ForeignKey(BusinessMasterCandidate,on_delete=models.PROTECT,related_name='decisions')
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    outcome=models.CharField(max_length=24,choices=[('proposed','人工修订候选'),('technical','已技术核验'),('confirmed','已业务确认'),('returned','退回补证')])
    reason=models.TextField()
    data=models.JSONField(default=dict)
    supplier=models.ForeignKey(Supplier,on_delete=models.PROTECT,null=True,blank=True)
    contract=models.ForeignKey(SupplierContract,on_delete=models.PROTECT,null=True,blank=True)
    idempotency_key=models.UUIDField(unique=True)
    created_at=models.DateTimeField(auto_now_add=True)
    def save(self,*args,**kwargs):
        if not self._state.adding:raise ValidationError('审核记录不可覆盖')
        self.full_clean();return super().save(*args,**kwargs)
    def delete(self,*args,**kwargs):raise ValidationError('审核记录不可删除')

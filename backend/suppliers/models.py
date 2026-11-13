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


# --- 供应商管理制度 RKWT-WL-ZD001 V2.0 -------------------------------------------------------
# Status (can the supplier be used) and rating (how it performed) are kept apart (制度 7.5).
STATUSES = [('applying', '申请中'), ('pending_fix', '待补正'), ('trial', '试用'), ('effective', '有效'),
            ('rectifying', '限期整改'), ('suspended', '暂停使用'), ('dormant', '休眠'), ('exited', '退出'), ('blacklisted', '黑名单')]
RISKS = [('high', '高'), ('medium', '中'), ('low', '低')]
GRADES = [('A', 'A 优选'), ('B', 'B 合格'), ('C', 'C 条件合格'), ('D', 'D 不合格'), ('N', 'N 未评级')]
SOURCES = [('previous', '既往合作'), ('internal', '内部推荐'), ('qualified_list', '合格库'), ('procurement', '采购响应'), ('other', '其他')]
# 附件6 的六类事项
MATTERS = [('admission', '新供应商入库'), ('exception', '现场替代核验或例外准入'),
           ('qualification', '试用转有效、待补正转正及品类资格调整（含信息变更）'), ('rating', '年度评级及整改措施'),
           ('status', '暂停、休眠、再启用、退出、黑名单'), ('appeal', '申诉复核')]
EVALUATION_TABLES = [('4.1', '物资及设备采购类'), ('4.2', '工程施工类'), ('4.3', '设备维保及技术服务类'),
                     ('4.4', '设计咨询类'), ('4.5', '营销策划类'), ('4.6', '行政人事及其他专业服务类')]


class SupplierProfile(models.Model):
    """Entity-level facts of one supplier (一企一档); the original Supplier row stays as it is."""
    supplier = models.OneToOneField(Supplier, on_delete=models.PROTECT, related_name='profile')
    legal_representative = models.CharField(max_length=100, blank=True)
    actual_controller = models.CharField(max_length=200, blank=True)
    registered_address = models.CharField(max_length=300, blank=True)
    office_address = models.CharField(max_length=300, blank=True)
    established_on = models.DateField(null=True, blank=True)
    source = models.CharField(max_length=20, choices=SOURCES, blank=True)
    recommender = models.CharField(max_length=200, blank=True)
    related_parties = models.TextField(blank=True)
    # Restricted fields (制度 9.3): shown only with view_supplier_sensitive.
    tax_info = models.TextField(blank=True)
    bank_name = models.CharField(max_length=200, blank=True)
    bank_account = models.CharField(max_length=60, blank=True)
    # Entity-wide blacklist (制度 8.4); per-category status lives on the qualification.
    blacklisted = models.BooleanField(default=False)
    blacklist_until = models.DateField(null=True, blank=True)
    blacklist_scope = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        permissions = [('manage_supplier_records', '供应商管理员：维护供应商库、复核登记'),
                       ('initiate_supplier_matters', '主办部门经办：发起准入、变更、评价和状态事项'),
                       ('evaluate_supplier', '填写和确认履约评价'),
                       ('view_supplier_sensitive', '查看收款账户、税务等敏感资料'),
                       ('configure_supplier_approvals', '按公司授权配置审批流程')]


class SupplierCategory(models.Model):
    """附件1 三级分类目录；编码取消后不复用。"""
    code = models.CharField(max_length=10, unique=True)
    level1_code = models.CharField(max_length=4)
    level1 = models.CharField(max_length=60)
    level2 = models.CharField(max_length=60)
    level3 = models.CharField(max_length=200)
    default_risk = models.CharField(max_length=10, choices=RISKS)
    evaluation_table = models.CharField(max_length=4, choices=EVALUATION_TABLES)
    lead_department = models.CharField(max_length=120)
    key_documents = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ['code']

    def __str__(self):
        return f'{self.level1} / {self.level2}'


class SupplierQualification(models.Model):
    """One category qualification of one supplier, approved, evaluated and adjusted on its own (制度 3.2)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='qualifications')
    category = models.ForeignKey(SupplierCategory, on_delete=models.PROTECT, related_name='qualifications')
    service_area = models.CharField(max_length=200, blank=True)
    lead_department = models.CharField(max_length=120, blank=True)
    risk_level = models.CharField(max_length=10, choices=RISKS)
    status = models.CharField(max_length=15, choices=STATUSES, default='applying')
    admission_conclusion = models.TextField(blank=True)
    trial_since = models.DateField(null=True, blank=True)
    effective_since = models.DateField(null=True, blank=True)
    # Exception admission is valid only for the approved matter and period (制度 4.7).
    exception_scope = models.TextField(blank=True)
    exception_until = models.DateField(null=True, blank=True)
    documents_due = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['supplier__name', 'category__code']
        constraints = [models.UniqueConstraint(fields=['supplier', 'category'], name='supplier_one_qualification_per_category')]


class SupplierLicense(models.Model):
    """Each licence on its own record (制度 5.3)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='licenses')
    categories = models.ManyToManyField(SupplierCategory, blank=True, related_name='licenses')
    license_type = models.CharField(max_length=120)
    number = models.CharField(max_length=120, blank=True)
    issuer = models.CharField(max_length=200, blank=True)
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    is_key = models.BooleanField(default=False)
    file_reference = models.CharField(max_length=500, blank=True)
    verified_on = models.DateField(null=True, blank=True)
    review_state = models.CharField(max_length=12, choices=[('pending', '待核验'), ('verified', '已核验'), ('rejected', '不符')], default='pending')
    responsible = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    source_note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['expires_on', 'license_type']


class SupplierApprovalStep(models.Model):
    """Approval chain per 附件6 matter, set by an administrator from the company's authorisation; nothing is preset."""
    matter = models.CharField(max_length=20, choices=MATTERS)
    order = models.PositiveSmallIntegerField()
    label = models.CharField(max_length=100)
    group = models.ForeignKey('auth.Group', on_delete=models.PROTECT, related_name='+')
    authority_reference = models.CharField(max_length=300)

    class Meta:
        ordering = ['matter', 'order']
        constraints = [models.UniqueConstraint(fields=['matter', 'order'], name='supplier_approval_step_order')]


class SupplierApproval(models.Model):
    """One matter going through its approval chain; the change it carries is applied only after the last step."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    matter = models.CharField(max_length=20, choices=MATTERS)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True, blank=True, related_name='approvals')
    qualification = models.ForeignKey(SupplierQualification, on_delete=models.PROTECT, null=True, blank=True, related_name='approvals')
    title = models.CharField(max_length=300)
    payload = models.JSONField(default=dict)
    facts = models.TextField()
    state = models.CharField(max_length=12, choices=[('pending', '审批中'), ('approved', '已批准'), ('rejected', '未批准'), ('withdrawn', '已撤回')], default='pending')
    steps = models.JSONField(default=list)  # chain snapshot taken when submitted
    current_step = models.PositiveSmallIntegerField(default=0)
    initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    notify_supplier = models.BooleanField(default=True)
    notified_on = models.DateField(null=True, blank=True)
    applied = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class SupplierApprovalAction(models.Model):
    approval = models.ForeignKey(SupplierApproval, on_delete=models.PROTECT, related_name='actions')
    step = models.PositiveSmallIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    decision = models.CharField(max_length=10, choices=[('review', '复核登记'), ('approve', '同意'), ('reject', '不同意'), ('withdraw', '撤回')])
    comment = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']


class SupplierStatusChange(models.Model):
    """Every status change, never edited or deleted (制度 9.4)."""
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='status_changes')
    qualification = models.ForeignKey(SupplierQualification, on_delete=models.PROTECT, null=True, blank=True, related_name='status_changes')
    from_status = models.CharField(max_length=15, blank=True)
    to_status = models.CharField(max_length=15)
    reason = models.TextField()
    temporary = models.BooleanField(default=False)
    approval = models.ForeignKey(SupplierApproval, on_delete=models.PROTECT, null=True, blank=True, related_name='status_changes')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class SupplierAdmission(models.Model):
    """附件2 准入资格预审及现场核验表."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True, blank=True, related_name='admissions')
    name = models.CharField(max_length=200)
    unified_credit_code = models.CharField(max_length=18, blank=True)
    basic = models.JSONField(default=dict)
    categories = models.ManyToManyField(SupplierCategory, related_name='admissions')
    prequal = models.JSONField(default=dict)
    verification = models.JSONField(default=dict)
    exception = models.JSONField(default=dict)
    risk_level = models.CharField(max_length=10, choices=RISKS, blank=True)
    conclusion = models.CharField(max_length=12, choices=[('trial', '同意试用入库'), ('pending_fix', '待补正'), ('rejected', '不予准入')], blank=True)
    documents_due = models.DateField(null=True, blank=True)
    checks = models.JSONField(default=dict)
    ai_extraction = models.JSONField(default=dict, blank=True)
    state = models.CharField(max_length=12, choices=[('draft', '草稿'), ('submitted', '审批中'), ('approved', '已入库'), ('rejected', '未通过')], default='draft')
    approval = models.ForeignKey(SupplierApproval, on_delete=models.PROTECT, null=True, blank=True, related_name='admissions')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']


class ContractPerformance(models.Model):
    """制度 6.1 contract registration facts, kept beside the original contract row."""
    contract = models.OneToOneField(SupplierContract, on_delete=models.PROTECT, related_name='performance')
    qualification = models.ForeignKey(SupplierQualification, on_delete=models.PROTECT, null=True, blank=True, related_name='contracts')
    service_scope = models.TextField(blank=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    warranty_until = models.DateField(null=True, blank=True)
    owner_name = models.CharField(max_length=100, blank=True)
    evaluation_due = models.DateField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class PerformanceEvent(models.Model):
    """履约事实 (制度 6.2): not left in chats, mail or personal sheets."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='performance_events')
    contract = models.ForeignKey(SupplierContract, on_delete=models.PROTECT, null=True, blank=True, related_name='performance_events')
    kind = models.CharField(max_length=12, choices=[('quality', '质量'), ('safety', '安全'), ('progress', '进度'), ('response', '响应'),
                                                    ('complaint', '投诉'), ('acceptance', '验收'), ('breach', '违约'), ('other', '其他')])
    occurred_on = models.DateField()
    description = models.TextField()
    evidence = models.TextField()
    severity = models.CharField(max_length=8, choices=[('general', '一般'), ('major', '重大')], default='general')
    redline = models.BooleanField(default=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-occurred_on']


class SupplierEvaluation(models.Model):
    """附件3 单次履约评价：70 通用 + 30 专项；分数由程序计算，人工确认。"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='evaluations')
    contract = models.ForeignKey(SupplierContract, on_delete=models.PROTECT, related_name='evaluations')
    qualification = models.ForeignKey(SupplierQualification, on_delete=models.PROTECT, null=True, blank=True, related_name='evaluations')
    table = models.CharField(max_length=4, choices=EVALUATION_TABLES)
    eval_type = models.CharField(max_length=10, choices=[('milestone', '关键节点'), ('periodic', '季度/周期'), ('completion', '合同完结'), ('special', '专项')])
    period = models.CharField(max_length=100)
    items = models.JSONField(default=list)
    redistribution_reason = models.TextField(blank=True)
    general_score = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    special_score = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    total = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    grade = models.CharField(max_length=1, choices=GRADES, blank=True)
    redline = models.BooleanField(default=False)
    redline_note = models.TextField(blank=True)
    strengths = models.TextField(blank=True)
    problems = models.TextField(blank=True)
    duplicate_note = models.TextField(blank=True)
    # Year amounts for the annual rating (附件4): settlement accepted in the rated year, or workload.
    rated_year = models.PositiveSmallIntegerField(null=True, blank=True)
    settlement_in_year = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    workload = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    ai_suggestion = models.JSONField(default=dict, blank=True)
    state = models.CharField(max_length=10, choices=[('draft', '草稿'), ('confirmed', '已确认')], default='draft')
    evaluator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class Rectification(models.Model):
    """整改要求 (制度 6.7、附件4 第三节)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='rectifications')
    evaluation = models.ForeignKey(SupplierEvaluation, on_delete=models.PROTECT, null=True, blank=True, related_name='rectifications')
    event = models.ForeignKey(PerformanceEvent, on_delete=models.PROTECT, null=True, blank=True, related_name='rectifications')
    source = models.CharField(max_length=12, choices=[('evaluation', '履约评价'), ('license', '资质维护'), ('complaint', '投诉'), ('inspection', '检查'), ('breach', '违约'), ('other', '其他')])
    facts = models.TextField()
    evidence = models.TextField()
    requirement = models.TextField()
    deadline = models.DateField()
    responsible = models.CharField(max_length=100)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    supplier_reply = models.TextField(blank=True)
    review_conclusion = models.CharField(max_length=12, choices=[('passed', '通过'), ('more', '限期补充'), ('failed', '不通过')], blank=True)
    review_note = models.TextField(blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['deadline']


class SupplierInvitation(models.Model):
    """采购邀请及响应 (制度 5.1)."""
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='invitations')
    category = models.ForeignKey(SupplierCategory, on_delete=models.PROTECT, related_name='+')
    project = models.CharField(max_length=250)
    invited_on = models.DateField()
    effective = models.BooleanField(default=True)
    responded = models.BooleanField(default=False)
    reasonable_refusal = models.BooleanField(default=False)
    refusal_reason = models.CharField(max_length=300, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-invited_on']


class AnnualRating(models.Model):
    """附件4 年度综合评级：程序计算、人工提报、按授权审批。"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='annual_ratings')
    qualification = models.ForeignKey(SupplierQualification, on_delete=models.PROTECT, null=True, blank=True, related_name='annual_ratings')
    year = models.PositiveSmallIntegerField()
    method = models.CharField(max_length=10, choices=[('amount', '合同金额加权'), ('workload', '工作量加权'), ('equal', '等权'), ('single', '直接采用该次分数'), ('none', '无有效数据')])
    calculation = models.JSONField(default=dict)
    score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    grade = models.CharField(max_length=1, choices=GRADES)
    risk_adjustment = models.CharField(max_length=8, choices=[('keep', '维持'), ('up', '上调'), ('down', '下调')], default='keep')
    facts = models.TextField(blank=True)
    approval = models.ForeignKey(SupplierApproval, on_delete=models.PROTECT, null=True, blank=True, related_name='ratings')
    state = models.CharField(max_length=10, choices=[('draft', '草稿'), ('submitted', '审批中'), ('approved', '已生效'), ('rejected', '未批准')], default='draft')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-year', 'supplier__name']


class SupplierAppeal(models.Model):
    """申诉 (制度 8.6)：收到通知五个工作日内，由非原评价人员复核。"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='appeals')
    target_approval = models.ForeignKey(SupplierApproval, on_delete=models.PROTECT, null=True, blank=True, related_name='appeals')
    target_evaluation = models.ForeignKey(SupplierEvaluation, on_delete=models.PROTECT, null=True, blank=True, related_name='appeals')
    notified_on = models.DateField()
    submitted_on = models.DateField()
    request = models.TextField()
    evidence = models.TextField(blank=True)
    late = models.BooleanField(default=False)
    approval = models.ForeignKey(SupplierApproval, on_delete=models.PROTECT, null=True, blank=True, related_name='appeal_reviews')
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)


# --- 历史合同归集 -----------------------------------------------------------------------------
HISTORY_STATES = [('auto', '自动关联'), ('pending', '待确认'), ('conflict', '冲突'), ('unidentified', '无法识别供应商'),
                  ('income', '收入合同（非供应商）'), ('confirmed', '供应商归属已确认'), ('excluded', '已排除')]
AMOUNT_STATES = [('verified', '正式核实'), ('extracted', '提取金额'), ('chosen', '提取金额（人工选定）'), ('multiple', '多个不同金额'), ('unclear', '金额条款不明确'),
                 ('sheet_only', '仅有报价表合计'), ('missing', '金额缺失'), ('draft', '仅有草稿或未定稿文本')]


class HistoricalContract(models.Model):
    """One de-duplicated historical contract built from the contract candidates (copies and sub-folders merged).

    'auto' is a traceable link from the saved observations, not a business confirmation: only a
    verified SupplierContract (created through master_data.decide) carries an amount to the dashboard.
    Rows a person decided (decided_by set) are never changed by a rebuild.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.CharField(max_length=300, unique=True)
    code = models.CharField(max_length=60, blank=True)
    title = models.CharField(max_length=250)
    folder = models.CharField(max_length=500)
    kind = models.CharField(max_length=10, choices=[('purchase', '付款合同'), ('income', '收款合同'), ('unknown', '未标明')])
    state = models.CharField(max_length=14, choices=HISTORY_STATES)
    reason = models.CharField(max_length=300, blank=True)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True, blank=True, related_name='historical_contracts')
    contract = models.ForeignKey(SupplierContract, on_delete=models.PROTECT, null=True, blank=True, related_name='historical_records')
    candidates = models.ManyToManyField(BusinessMasterCandidate, related_name='historical_contracts')
    parties = models.JSONField(default=list)   # [{name, score, documents, evidence: {path, method, locator}}]
    facts = models.JSONField(default=dict)     # proposed number, date, amount and their basis, from the observations
    sources = models.JSONField(default=list)   # each original file once: {path, sha256, extension}
    copies = models.PositiveIntegerField(default=1)
    rule_version = models.CharField(max_length=40)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    # Contract amount candidates (CONTRACT-AMOUNT-1): traceable values from the contract text, kept apart from the
    # verified ledger amount. An extracted amount is never part of a formal total.
    amount_state = models.CharField(max_length=12, choices=AMOUNT_STATES, blank=True)
    extracted_amount = models.DecimalField(max_digits=20, decimal_places=2, null=True, blank=True)
    amount_year = models.PositiveIntegerField(null=True, blank=True)
    amount_evidence = models.JSONField(default=dict)    # {path, sha256, locator, snippet, method, basis}
    amount_candidates = models.JSONField(default=list)  # every distinct value with its evidence and role
    amount_reason = models.CharField(max_length=300, blank=True)
    amount_chosen_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    amount_chosen_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-code', 'folder']
        indexes = [models.Index(fields=['state']), models.Index(fields=['supplier', 'state']), models.Index(fields=['amount_state'])]

    def __str__(self):
        return self.title


# --- 地域信息 (LOCATION-EVIDENCE-1) -------------------------------------------------------------
LOCATION_SUBJECTS = [('supplier', '供应商所在地'), ('site', '项目实施地点')]
LOCATION_SOURCES = [('uscc', '统一社会信用代码登记机关'), ('address', '合同中的供应商地址'), ('site', '合同工程地点'), ('manual', '人工登记')]
LOCATION_STATES = [('candidate', '原文提取·待确认'), ('confirmed', '已确认'), ('rejected', '已驳回')]


class LocationEvidence(models.Model):
    """One place read from an original document (or entered by a person with its basis), never from a name.

    A candidate keeps its file, fingerprint, paragraph and the words around it. Only a person confirms or
    rejects it; a rescan never changes a decided row. The map shows candidates and confirmed places apart.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.CharField(max_length=64, unique=True)
    subject = models.CharField(max_length=10, choices=LOCATION_SUBJECTS)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True, blank=True, related_name='locations')
    historical = models.ForeignKey(HistoricalContract, on_delete=models.PROTECT, null=True, blank=True, related_name='locations')
    source = models.CharField(max_length=10, choices=LOCATION_SOURCES)
    value = models.CharField(max_length=300)
    division_code = models.CharField(max_length=6, blank=True)
    division_level = models.CharField(max_length=10, blank=True)
    province = models.CharField(max_length=40, blank=True)
    city = models.CharField(max_length=60, blank=True)
    district = models.CharField(max_length=60, blank=True)
    evidence = models.JSONField(default=dict)
    state = models.CharField(max_length=10, choices=LOCATION_STATES, default='candidate')
    rule_version = models.CharField(max_length=40)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['subject', 'province', 'city', 'district']
        indexes = [models.Index(fields=['subject', 'state']), models.Index(fields=['supplier', 'state'])]
        constraints = [models.CheckConstraint(condition=~Q(state='confirmed') | Q(decided_by__isnull=False), name='location_confirmed_by_person'),
                       models.CheckConstraint(condition=~Q(subject='supplier') | Q(supplier__isnull=False), name='location_supplier_subject'),
                       models.CheckConstraint(condition=~Q(subject='site') | Q(historical__isnull=False), name='location_site_subject')]

    def __str__(self):
        return f'{self.get_subject_display()} {self.province}{self.city}{self.district}'

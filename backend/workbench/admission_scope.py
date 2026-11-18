"""Server-owned provenance on existing admission JSON; never a permission grant."""
from django.core.exceptions import PermissionDenied,ValidationError
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.db import transaction
from backend.suppliers.models import SupplierAdmission
from . import document_access as access
from .reviewed_uploads import checked,approved
KEY='_nas_scope_v1'


def limited(user):return access.enabled() and not access.is_admin(user)


def scope_of(item):return (item.basic or {}).get(KEY) or {}


def assigned_reviewer(user,item,scope):
    if user.pk in scope.get('reviewers',[]) and user.has_perm('suppliers.manage_supplier_records'):
        return True
    if not item.approval_id or item.approval.state!='pending':
        return False
    from backend.suppliers.lifecycle import can_act, waiting_for
    return isinstance(waiting_for(item.approval),int) and can_act(user,item.approval)


def require_item(user,item,write=False,audit=True):
    if not limited(user):return
    scope=scope_of(item)
    try:
        owner=item.created_by_id==user.pk
        if not scope or (not owner and (write or not assigned_reviewer(user,item,scope))):raise PermissionDenied('申请不在本人处理范围')
        if not user.has_perm('suppliers.view_supplier'):raise PermissionDenied('缺少供应商查询权限')
        allowed={str(u.pk) for u in approved(user,scope['project'])}
        if not scope['uploads'] or not set(scope['uploads'])<=allowed:raise PermissionDenied('附件已撤权')
        if item.supplier_id:
            from .business_scope import require_supplier
            require_supplier(user,item.supplier_id)
    except (PermissionDenied,KeyError):
        if audit:access.audit(user,'admission_denied',admission_id=str(item.pk),write=write)
        raise PermissionDenied('申请、项目或关联资料未获完整授权') from None


def visible(user):
    qs=SupplierAdmission.objects.select_related('approval')
    if not limited(user):return qs
    return qs.filter(pk__in=[i.pk for i in qs if can_read(user,i)])


def can_read(user,item):
    try:require_item(user,item,audit=False);return True
    except PermissionDenied:return False


def build_scope(user,post,item=None):
    previous=scope_of(item) if item else {}
    if item:require_item(user,item,write=True)
    ids=list(dict.fromkeys(post.getlist('scope_uploads') or previous.get('uploads',[])))
    if not ids:raise ValidationError('请选择本项目已审核并授权的申请附件')
    uploads=[checked(user,pk)[0] for pk in ids]
    project=uploads[0].cluster_id
    if not project or any(u.cluster_id!=project or u.occurrence.cluster_id!=project for u in uploads):raise PermissionDenied('申请附件必须属于同一个已授权项目')
    if previous and str(project)!=previous['project']:raise PermissionDenied('不能更换申请项目')
    reviewers=post.getlist('scope_reviewers') or previous.get('reviewers',[])
    found=[]
    for uid in set(reviewers):
        try:uid=int(uid)
        except (ValueError,TypeError):raise PermissionDenied('复核人编号无效')
        reviewer=get_user_model().objects.filter(pk=uid,is_active=True).first()
        if not reviewer or reviewer.pk==user.pk or not reviewer.has_perms(['suppliers.view_supplier','suppliers.manage_supplier_records']):raise PermissionDenied('资料复核人必须是独立的有效岗位人员')
        for upload in uploads:checked(reviewer,upload.pk,project)
        found.append(reviewer.pk)
    if not found:raise ValidationError('请选择已获附件授权的独立资料复核人')
    return {**previous,'version':1,'project':str(project),'uploads':[str(u.pk) for u in uploads],'reviewers':sorted(found),'creator':user.pk,'status':previous.get('status','draft')}


@transaction.atomic
def review_documents(user,item,action,note):
    item=SupplierAdmission.objects.select_for_update().get(pk=item.pk)
    require_item(user,item)
    if action not in ('return_for_correction','check_documents'):raise ValidationError('资料复核操作无效')
    scope=dict(scope_of(item))
    if item.created_by_id==user.pk or user.pk not in scope.get('reviewers',[]) or not user.has_perm('suppliers.manage_supplier_records'):raise PermissionDenied('仅独立资料复核人可以退回补正或登记资料复核')
    if item.state!='draft' or scope.get('status')!='awaiting_documents_review':raise ValidationError('当前申请未等待资料复核')
    if len(note.strip())<8:raise ValidationError('请填写至少8字的复核或补正说明')
    scope.update(status='needs_correction' if action=='return_for_correction' else 'documents_checked',review_note=note[:1000],reviewed_by=user.pk,reviewed_at=timezone.now().isoformat())
    scope.pop('reviewed_data_sha256',None)
    if action=='check_documents':scope['reviewed_data_sha256']=data_digest(item)
    item.basic={**item.basic,KEY:scope};item.save(update_fields=['basic','updated_at'])
    from backend.suppliers.lifecycle import log
    log(user,'admission.'+action,item,{'scope':scope})
    access.audit(user,'admission_'+action,admission_id=str(item.pk))
    return item


def guard_submit(user,item):
    if limited(user):
        require_item(user,item,write=True)
        scope=scope_of(item)
        if scope.get('status')!='documents_checked' or scope.get('reviewed_data_sha256')!=data_digest(item):raise ValidationError('申请资料已变化，请重新提交独立资料复核')
        reviewer=get_user_model().objects.filter(pk=scope.get('reviewed_by'),is_active=True).first()
        if not reviewer or reviewer.pk==item.created_by_id:raise PermissionDenied('独立资料复核身份失效')
        require_item(reviewer,item)


def safe_checks(user,checks):
    if not limited(user):return checks
    from .business_scope import complete_suppliers
    allowed=set(complete_suppliers(user).values_list('pk',flat=True))
    findings=[]
    for f in checks['findings']:
        supplier=f.get('supplier')
        findings.append(f if supplier and supplier.pk in allowed else {'level':f['level'],'text':'存在资料一致性或风控核查事项，请由具备相应主体权限的人员复核'})
    return {**checks,'findings':findings}


def data_digest(item):
    from backend.core.validation import canonical_digest
    scope=scope_of(item)
    return canonical_digest({'name':item.name,'credit':item.unified_credit_code,'supplier':str(item.supplier_id),
        'basic':{k:v for k,v in item.basic.items() if k!=KEY},'prequal':item.prequal,'verification':item.verification,
        'exception':item.exception,'risk':item.risk_level,'conclusion':item.conclusion,'documents_due':str(item.documents_due),
        'categories':sorted(item.categories.values_list('code',flat=True)),
        'scope':{k:scope.get(k) for k in ('project','uploads','reviewers','creator')}})

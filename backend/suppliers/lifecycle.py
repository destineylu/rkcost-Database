"""Supplier matters under 制度 and 附件6: everything that changes a supplier's standing goes through here.

A matter is initiated (主办部门), reviewed and registered by the 供应商管理员, then approved step by step
along the chain an administrator configured from the company's authorisation. The change it carries
is applied only after the last approval. Nothing is ever deleted; every change leaves a record.
"""
import uuid
from datetime import date
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from backend.core.publication_policy import fresh_actor

from . import policy
from .models import (MATTERS, AnnualRating, ContractPerformance, PerformanceEvent, Rectification, Supplier, SupplierAdmission,
                     SupplierAppeal, SupplierApproval, SupplierApprovalAction, SupplierApprovalStep, SupplierChangeLog,
                     SupplierEvaluation, SupplierInvitation, SupplierProfile, SupplierQualification, SupplierStatusChange)

MATTER_LABELS = dict(MATTERS)
PROFILE_FIELDS = ('legal_representative', 'actual_controller', 'registered_address', 'office_address', 'established_on', 'source',
                  'recommender', 'related_parties', 'tax_info', 'bank_name', 'bank_account')
SUPPLIER_FIELDS = ('name', 'unified_credit_code', 'region', 'contact_name', 'contact_phone')


def need(actor, *perms):
    actor = fresh_actor(actor)
    if not actor or not any(actor.has_perm('suppliers.' + p) for p in perms):
        raise PermissionDenied('当前账号没有该供应商事项的权限')
    return actor


def text(value, label, minimum=4, limit=4000):
    value = (value or '').strip()
    if len(value) < minimum:
        raise ValidationError(f'请填写{label}（至少{minimum}个字）')
    return value[:limit]


def log(actor, action, obj, snapshot):
    SupplierChangeLog.objects.create(actor=actor, action=action, object_type=type(obj).__name__, object_id=obj.pk, snapshot=snapshot)


def profile_of(supplier):
    return SupplierProfile.objects.get_or_create(supplier=supplier)[0]


# --- approvals ---------------------------------------------------------------------------------

def chain(matter):
    return [{'order': s.order, 'label': s.label, 'group': s.group_id, 'group_name': s.group.name, 'authority': s.authority_reference}
            for s in SupplierApprovalStep.objects.filter(matter=matter).select_related('group')]


@transaction.atomic
def submit(actor, matter, *, title, facts, payload, supplier=None, qualification=None, notify=True):
    """Starts a matter. Refused while the chain for it is not configured: approval levels are never invented."""
    actor = need(actor, 'initiate_supplier_matters', 'manage_supplier_records')
    if matter not in MATTER_LABELS:
        raise ValidationError('事项类型无效')
    steps = chain(matter)
    if not steps:
        raise ValidationError(f'附件6“{MATTER_LABELS[matter]}”的审批层级尚未按公司授权配置，请管理员先在“审批设置”中配置后再提交')
    approval = SupplierApproval.objects.create(matter=matter, supplier=supplier, qualification=qualification, title=title[:300],
                                               facts=text(facts, '事实及依据', 8), payload=payload, steps=steps, initiated_by=actor, notify_supplier=notify)
    log(actor, 'supplier_matter_submit', approval, {'matter': matter, 'title': title, 'payload': payload})
    return approval


def waiting_for(approval):
    """'review' while the 供应商管理员 has not registered it, else the index of the step to act on."""
    if approval.state != 'pending':
        return None
    if approval.reviewed_by_id is None:
        return 'review'
    return approval.current_step


def can_act(actor, approval):
    stage = waiting_for(approval)
    if stage is None:
        return False
    acted = set(approval.actions.values_list('actor_id', flat=True))
    # 申诉复核与原评价、原审批人员分离（制度8.6）。
    excluded = {int(x) for x in approval.payload.get('excluded', []) if str(x).isdigit()}
    if actor.pk in acted or actor.pk == approval.initiated_by_id or actor.pk in excluded:
        return False
    if stage == 'review':
        return actor.has_perm('suppliers.manage_supplier_records')
    step = approval.steps[stage]
    return actor.groups.filter(pk=step['group']).exists()


@transaction.atomic
def act(actor, approval_id, decision, comment):
    actor = fresh_actor(actor)
    approval = SupplierApproval.objects.select_for_update().get(pk=approval_id)
    from backend.workbench.pending_scope import require_approval
    require_approval(actor,approval)
    comment = text(comment, '意见', 2, 2000)
    if decision == 'withdraw':
        if actor.pk != approval.initiated_by_id or approval.state != 'pending':
            raise PermissionDenied('只有发起人可撤回审批中的事项')
        approval.state = 'withdrawn'
        approval.decided_at = timezone.now()
        approval.save(update_fields=['state', 'decided_at'])
        SupplierApprovalAction.objects.create(approval=approval, step=approval.current_step, actor=actor, decision='withdraw', comment=comment)
        undo(actor, approval)
        return approval
    if not can_act(actor, approval):
        raise PermissionDenied('当前不是你处理的环节：发起人、已处理过本事项的人不能再处理；复核由供应商管理员登记，各级审批由配置的岗位组处理')
    stage = waiting_for(approval)
    if decision not in ('approve', 'reject'):
        raise ValidationError('请选择同意或不同意')
    SupplierApprovalAction.objects.create(approval=approval, step=0 if stage == 'review' else stage + 1, actor=actor,
                                          decision='review' if stage == 'review' and decision == 'approve' else decision, comment=comment)
    if decision == 'reject':
        approval.state = 'rejected'
        approval.decided_at = timezone.now()
        approval.save(update_fields=['state', 'decided_at'])
        undo(actor, approval)
        return approval
    if stage == 'review':
        approval.reviewed_by = actor
        approval.save(update_fields=['reviewed_by'])
        return approval
    approval.current_step += 1
    if approval.current_step >= len(approval.steps):
        approval.state = 'approved'
        approval.decided_at = timezone.now()
        approval.save(update_fields=['state', 'current_step', 'decided_at'])
        apply(actor, approval)
    else:
        approval.save(update_fields=['current_step'])
    return approval


def mark_notified(actor, approval_id, notified_on):
    actor = need(actor, 'manage_supplier_records')
    approval = SupplierApproval.objects.get(pk=approval_id)
    if approval.state not in ('approved', 'rejected'):
        raise ValidationError('审批结束后才能登记通知')
    approval.notified_on = notified_on
    approval.save(update_fields=['notified_on'])
    log(actor, 'supplier_matter_notified', approval, {'notified_on': str(notified_on)})


def set_status(actor, qualification, to_status, reason, approval=None, temporary=False):
    previous = qualification.status
    qualification.status = to_status
    today = date.today()
    if to_status == 'trial' and not qualification.trial_since:
        qualification.trial_since = today
    if to_status == 'effective':
        qualification.effective_since = today
    qualification.save()
    SupplierStatusChange.objects.create(supplier=qualification.supplier, qualification=qualification, from_status=previous, to_status=to_status,
                                        reason=reason, temporary=temporary, approval=approval, actor=actor)


def apply(actor, approval):
    """Carries out an approved matter. Each action names what it changes; nothing else is touched."""
    p = approval.payload
    action = p.get('action')
    if action == 'admit':
        admit(actor, approval)
    elif action == 'set_status':
        targets = list(SupplierQualification.objects.filter(pk__in=p.get('qualifications', [])))
        for q in targets:
            if p.get('temporary') and q.status == p['to']:
                continue  # already suspended at once; the approval confirms it
            set_status(actor, q, p['to'], approval.title, approval)
        if p.get('to') == 'blacklisted' and approval.supplier:
            profile = profile_of(approval.supplier)
            profile.blacklisted = True
            profile.blacklist_until = date.fromisoformat(p['blacklist_until']) if p.get('blacklist_until') else None
            profile.blacklist_scope = p.get('blacklist_scope', '')
            profile.save()
            SupplierStatusChange.objects.create(supplier=approval.supplier, to_status='blacklisted', reason=approval.title, approval=approval, actor=actor)
        if p.get('to') == 'effective' and p.get('lift_blacklist') and approval.supplier:
            profile = profile_of(approval.supplier)
            profile.blacklisted = False
            profile.save()
    elif action == 'update_profile':
        supplier = approval.supplier
        before = {}
        for key, value in p.get('supplier', {}).items():
            if key in SUPPLIER_FIELDS:
                before[key] = getattr(supplier, key)
                setattr(supplier, key, value)
        supplier.full_clean()
        supplier.save()
        profile = profile_of(supplier)
        for key, value in p.get('profile', {}).items():
            if key in PROFILE_FIELDS:
                before['profile.' + key] = str(getattr(profile, key) or '')
                if key == 'established_on':
                    value = date.fromisoformat(value) if value else None
                setattr(profile, key, value)
        profile.save()
        log(actor, 'supplier_profile_change', supplier, {'before': before, 'after': p, 'approval': str(approval.pk)})
    elif action == 'add_qualification':
        q = SupplierQualification.objects.create(supplier=approval.supplier, category_id=p['category'], service_area=p.get('service_area', ''),
                                                 lead_department=p.get('lead_department', ''), risk_level=p['risk_level'], status='applying')
        set_status(actor, q, p.get('to', 'trial'), approval.title, approval)
    elif action == 'rating':
        rating = AnnualRating.objects.get(pk=p['rating'])
        rating.state = 'approved'
        rating.save(update_fields=['state'])
        if rating.qualification and rating.risk_adjustment != 'keep':
            order = ['low', 'medium', 'high']
            q = rating.qualification
            index = order.index(q.risk_level) + (1 if rating.risk_adjustment == 'up' else -1)
            q.risk_level = order[min(max(index, 0), 2)]
            q.save(update_fields=['risk_level', 'updated_at'])
    elif action == 'appeal':
        log(actor, 'supplier_appeal_decided', approval, {'outcome': p.get('outcome'), 'appeal': p.get('appeal')})
    approval.applied = True
    approval.save(update_fields=['applied'])


def undo(actor, approval):
    """A rejected or withdrawn matter: undo a temporary suspension, release an admission or rating draft."""
    p = approval.payload
    if p.get('action') == 'set_status' and p.get('temporary'):
        for q in SupplierQualification.objects.filter(pk__in=p.get('qualifications', [])):
            previous = p.get('previous', {}).get(str(q.pk))
            if previous and q.status == p['to']:
                set_status(actor, q, previous, '临时暂停未获批准，恢复原状态：' + approval.title, approval)
    if p.get('action') == 'admit':
        SupplierAdmission.objects.filter(pk=p.get('admission')).update(state='rejected')
    if p.get('action') == 'rating':
        AnnualRating.objects.filter(pk=p.get('rating')).update(state='rejected')


# --- admission (附件2) ---------------------------------------------------------------------------

PREQUAL_ITEMS = [('subject', '主体资格', '营业执照、信用代码、经营状态、授权关系'), ('category', '申请品类', '与申请三级品类相匹配的经营范围、能力和服务区域'),
                 ('license', '专业资质', '行业许可、资质证书、人员证书、厂家授权及有效期'), ('cases', '同类业绩', '近三年项目、客户、合同、验收或服务证明'),
                 ('resources', '人员设备', '核心人员、设备、产能、排班或资源配置'), ('credit', '信用及风险', '诉讼、处罚、失信、事故及异常经营'),
                 ('related', '关联关系', '实际控制人、关联企业及利益冲突'), ('finance', '财税及收款', '税务资料、账户信息和开票能力'),
                 ('integrity', '廉洁及真实性承诺', '廉洁承诺、资料真实性承诺')]
VERIFY_ITEMS = [('site', '经营场所及产能'), ('people', '人员能力'), ('cases', '同类业绩'), ('quality', '质量及安全控制'), ('supply', '履约及应急保障'), ('other', '其他风险')]
VERIFY_METHODS = [('site', '现场考察'), ('visit', '客户回访'), ('sample', '样品测试'), ('plan', '方案评审'), ('video', '视频访谈'), ('third', '第三方资料核验')]
EXCEPTIONS = [('none', '不适用'), ('emergency', '应急'), ('oem', '原厂/授权'), ('monopoly', '垄断行业'), ('specialist', '专业不可替代'), ('marketing', '营销时效'), ('other', '其他')]


def admission_checks(admission, today=None):
    """Duplicate, blacklist and completeness checks shown before submitting (制度 3.4、4.2、4.3)."""
    today = today or date.today()
    basic, prequal, verification = admission.basic, admission.prequal, admission.verification
    findings = policy.duplicate_findings(admission.name, admission.unified_credit_code, basic.get('actual_controller', ''),
                                         basic.get('bank_account', ''), exclude=admission.supplier_id)
    findings += policy.blacklist_findings(admission.name, admission.unified_credit_code, today)
    missing = []
    if not admission.unified_credit_code and not basic.get('internal_code_reason'):
        missing.append('统一社会信用代码（境外主体、自然人等无代码的须说明并使用内部唯一编码）')
    for key, label, _ in PREQUAL_ITEMS:
        item = prequal.get(key) or {}
        if item.get('result') not in ('pass', 'fail'):
            missing.append(f'资格预审“{label}”未给出结论')
        elif not (item.get('evidence') or '').strip():
            missing.append(f'资格预审“{label}”缺证据或说明')
    # 制度 4.2.7：缺廉洁承诺、资料真实性承诺的，结论为不通过。
    if (prequal.get('integrity') or {}).get('result') == 'fail':
        findings.append({'level': 'block', 'text': '缺廉洁承诺或资料真实性承诺，资格预审不通过（制度4.2.7）'})
    failed = [label for key, label, _ in PREQUAL_ITEMS if (prequal.get(key) or {}).get('result') == 'fail']
    if failed:
        findings.append({'level': 'block', 'text': '资格预审未通过：' + '、'.join(failed) + '；未通过的不再进入现场考察和入库审批（制度4.2）'})
    if not admission.risk_level:
        missing.append('初始风险等级')
    elif admission.risk_level == 'high' and verification.get('method') != 'site' and (admission.exception.get('type') or 'none') == 'none':
        missing.append('高风险供应商原则上应现场考察（制度4.3）')
    people = [x for x in (verification.get('team') or '').replace('，', ',').replace('、', ',').split(',') if x.strip()]
    if verification.get('method') == 'site' and len(people) < (3 if admission.risk_level == 'high' else 2):
        missing.append('现场考察人数不足：高风险至少三人，其余至少两人（制度4.3）')
    if not verification.get('method') and (admission.exception.get('type') or 'none') == 'none':
        missing.append('现场或替代核验方式')
    if not admission.categories.exists():
        missing.append('申请品类')
    exception = admission.exception
    if (exception.get('type') or 'none') != 'none':
        for key, label in (('reason', '免现场核验原因及替代措施'), ('scope', '适用事项及期限'), ('plan', '风险控制及资料补齐计划'), ('until', '例外准入有效期至')):
            if not (exception.get(key) or '').strip():
                missing.append('例外准入：' + label)
    if not admission.conclusion:
        missing.append('入库结论')
    if admission.conclusion == 'pending_fix' and not admission.documents_due:
        missing.append('待补正资料的补齐期限')
    return {'findings': findings, 'missing': missing, 'blocked': any(f['level'] == 'block' for f in findings)}


@transaction.atomic
def submit_admission(actor, admission_id):
    actor = need(actor, 'initiate_supplier_matters', 'manage_supplier_records')
    admission = SupplierAdmission.objects.select_for_update().get(pk=admission_id)
    if admission.state != 'draft':
        raise ValidationError('该准入申请已提交')
    from backend.workbench.admission_scope import guard_submit,safe_checks
    guard_submit(actor,admission)
    checks = safe_checks(actor,admission_checks(admission))
    admission.checks = {'findings': [{k: v for k, v in f.items() if k != 'supplier'} for f in checks['findings']], 'missing': checks['missing'],
                        'checked_at': timezone.now().isoformat()}
    admission.save(update_fields=['checks', 'updated_at'])
    if checks['blocked']:
        raise ValidationError('存在不得准入的情形：' + '；'.join(f['text'] for f in checks['findings'] if f['level'] == 'block'))
    if checks['missing']:
        raise ValidationError('资料或结论不完整：' + '；'.join(checks['missing']))
    if admission.conclusion == 'rejected':
        raise ValidationError('结论为不予准入的申请不提交入库审批；请记录原因后保留')
    exception = (admission.exception.get('type') or 'none') != 'none'
    approval = submit(actor, 'exception' if exception else 'admission', supplier=admission.supplier,
                      title=('例外准入：' if exception else '新供应商入库：') + admission.name,
                      facts=f"申请品类：{'、'.join(str(c) for c in admission.categories.all())}；风险等级：{admission.get_risk_level_display()}；结论：{admission.get_conclusion_display()}",
                      payload={'action': 'admit', 'admission': str(admission.pk)})
    admission.state, admission.approval = 'submitted', approval
    admission.save(update_fields=['state', 'approval', 'updated_at'])
    return approval


def admit(actor, approval):
    """After approval: one entity record (existing one reused), one qualification per approved category (制度 4.4)."""
    admission = SupplierAdmission.objects.get(pk=approval.payload['admission'])
    supplier = admission.supplier
    if supplier is None:
        code = admission.unified_credit_code or ''
        if code and Supplier.objects.filter(unified_credit_code=code).exists():
            supplier = Supplier.objects.get(unified_credit_code=code)
        else:
            supplier = Supplier.objects.create(supplier_code='SUP-' + uuid.uuid4().hex[:10].upper(), name=admission.name,
                                               unified_credit_code=code, contact_name=admission.basic.get('contact_name', '')[:100],
                                               contact_phone=admission.basic.get('contact_phone', '')[:80], region=admission.basic.get('service_area', '')[:120])
    profile = profile_of(supplier)
    for key in PROFILE_FIELDS:
        value = admission.basic.get(key)
        if value and not getattr(profile, key):
            setattr(profile, key, date.fromisoformat(value) if key == 'established_on' else value)
    profile.save()
    exception = (admission.exception.get('type') or 'none') != 'none'
    status = 'pending_fix' if admission.conclusion == 'pending_fix' else 'trial'
    for category in admission.categories.all():
        q, created = SupplierQualification.objects.get_or_create(supplier=supplier, category=category, defaults={
            'risk_level': admission.risk_level, 'service_area': admission.basic.get('service_area', ''), 'lead_department': category.lead_department})
        q.risk_level = admission.risk_level
        q.admission_conclusion = admission.get_conclusion_display()
        q.documents_due = admission.documents_due
        if exception:
            q.exception_scope = admission.exception.get('scope', '')
            q.exception_until = date.fromisoformat(admission.exception['until']) if admission.exception.get('until') else None
        q.save()
        set_status(actor, q, status, approval.title, approval)
    admission.supplier, admission.state = supplier, 'approved'
    admission.save(update_fields=['supplier', 'state', 'updated_at'])
    log(actor, 'supplier_admitted', supplier, {'admission': str(admission.pk), 'approval': str(approval.pk), 'status': status})


# --- status matters (制度 5、8) -------------------------------------------------------------------

STATUS_ACTIONS = {'suspend': ('suspended', '暂停使用'), 'dormant': ('dormant', '休眠'), 'resume': ('effective', '再启用/恢复使用'),
                  'exit': ('exited', '退出'), 'blacklist': ('blacklisted', '黑名单'), 'rectify': ('rectifying', '限期整改'),
                  'to_effective': ('effective', '试用转有效'), 'fixed': ('trial', '待补正转正（试用）'),
                  # 制度 11.2 存量过渡：材料完整且仍合作的转有效；正在履约但材料不完整的转待补正。
                  'transition': ('effective', '存量过渡转有效'), 'pending_fix': ('pending_fix', '待补正')}


def request_status(actor, supplier, qualification_ids, kind, facts, *, temporary=False, blacklist_until=None, blacklist_scope=''):
    """制度 8.5：状态变更都要审批；紧急情况下供应商管理员可先临时暂停并补办审批（8.2）。"""
    to, label = STATUS_ACTIONS[kind]
    qualifications = list(SupplierQualification.objects.filter(supplier=supplier, pk__in=qualification_ids))
    if not qualifications and kind != 'blacklist':
        raise ValidationError('请选择适用的品类资格')
    if kind == 'blacklist' and len(facts.strip()) < 20:
        raise ValidationError('黑名单须写明适用主体、关联主体范围、事实依据、禁止事项和期限（制度8.4）')
    if kind == 'to_effective':
        for q in qualifications:
            ok, checks = policy.trial_check(q)
            if not ok:
                raise ValidationError(f'{q.category}：试用转有效条件未满足——' + '；'.join(t for passed, t in checks if not passed))
    if temporary:
        actor = need(actor, 'manage_supplier_records')
        if kind != 'suspend':
            raise ValidationError('只有暂停可以先临时执行')
    previous = {str(q.pk): q.status for q in qualifications}
    matter = 'qualification' if kind in ('to_effective', 'fixed', 'rectify', 'transition', 'pending_fix') else 'status'
    approval = submit(actor, matter, supplier=supplier, qualification=qualifications[0] if len(qualifications) == 1 else None,
                      title=f'{label}：{supplier.name}' + (f"（{'、'.join(str(q.category) for q in qualifications)}）" if qualifications else ''),
                      facts=facts, payload={'action': 'set_status', 'to': to, 'kind': kind, 'qualifications': [str(q.pk) for q in qualifications],
                                            'previous': previous, 'temporary': temporary, 'blacklist_until': blacklist_until or '', 'blacklist_scope': blacklist_scope})
    if temporary:
        for q in qualifications:
            set_status(fresh_actor(actor), q, to, '临时暂停（先行执行，待补办审批）：' + facts[:200], approval, temporary=True)
    return approval


def request_profile_change(actor, supplier, changes, facts):
    """制度 5.2：主体、账户、资质、控制权等变更须复核审批后更新，并保留历史版本。"""
    profile = profile_of(supplier)
    clean = {'supplier': {}, 'profile': {}}
    for key, value in changes.items():
        value = (value or '').strip()
        if key in SUPPLIER_FIELDS and value != (getattr(supplier, key) or ''):
            clean['supplier'][key] = value
        elif key in PROFILE_FIELDS and value != str(getattr(profile, key) or ''):
            clean['profile'][key] = value
    if not clean['supplier'] and not clean['profile']:
        raise ValidationError('没有需要变更的内容')
    if clean['supplier'].get('unified_credit_code'):
        dup = Supplier.objects.filter(unified_credit_code=clean['supplier']['unified_credit_code']).exclude(pk=supplier.pk).first()
        if dup:
            raise ValidationError(f'统一社会信用代码已属于“{dup.name}”，同一主体不得重复建档')
    return submit(actor, 'qualification', supplier=supplier, title='供应商信息变更：' + supplier.name, facts=facts,
                  payload={'action': 'update_profile', **clean})


# --- performance (制度 6、附件3) -----------------------------------------------------------------

def register_contract(actor, contract, values):
    actor = need(actor, 'initiate_supplier_matters', 'manage_supplier_records')
    perf, _ = ContractPerformance.objects.get_or_create(contract=contract)
    before = {k: str(getattr(perf, k) or '') for k in values}
    for key, value in values.items():
        if key == 'qualification':
            perf.qualification = SupplierQualification.objects.filter(pk=value, supplier=contract.supplier).first() if value else None
        elif key in ('start_date', 'end_date', 'warranty_until', 'evaluation_due'):
            setattr(perf, key, date.fromisoformat(value) if value else None)
        else:
            setattr(perf, key, value)
    perf.save()
    log(actor, 'contract_performance_registered', contract, {'before': before, 'after': values})
    return perf


def record_event(actor, supplier, values):
    actor = need(actor, 'initiate_supplier_matters', 'manage_supplier_records', 'evaluate_supplier')
    event = PerformanceEvent(supplier=supplier, recorded_by=actor, kind=values['kind'], occurred_on=date.fromisoformat(values['occurred_on']),
                             description=text(values.get('description'), '事件经过'), evidence=text(values.get('evidence'), '证据索引'),
                             severity=values.get('severity') or 'general', redline=values.get('redline') == 'yes')
    if values.get('contract'):
        event.contract = supplier.contracts.get(pk=values['contract'])
    event.full_clean()
    event.save()
    log(actor, 'performance_event', event, {'kind': event.kind, 'redline': event.redline})
    return event


@transaction.atomic
def save_evaluation(actor, evaluation, inputs, fields):
    """Saves a draft and its program-computed scores; confirmation is a separate, second-person step."""
    actor = need(actor, 'evaluate_supplier')
    if evaluation.state == 'confirmed':
        raise ValidationError('已确认的评价不能修改；如有错误请走申诉复核')
    for key in ('eval_type', 'period', 'redistribution_reason', 'redline_note', 'strengths', 'problems', 'duplicate_note'):
        if key in fields:
            setattr(evaluation, key, fields[key])
    evaluation.redline = fields.get('redline') == 'yes'
    for key in ('settlement_in_year', 'workload'):
        raw = (fields.get(key) or '').replace(',', '').strip()
        setattr(evaluation, key, Decimal(raw) if raw else None)
    if fields.get('rated_year'):
        evaluation.rated_year = int(fields['rated_year'])
    result = policy.score_evaluation(evaluation.table, inputs, redistribution_reason=evaluation.redistribution_reason,
                                     duplicate_note=evaluation.duplicate_note, redline=evaluation.redline)
    evaluation.items = [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in row.items()} for row in result['rows']]
    evaluation.general_score, evaluation.special_score, evaluation.total = result['general'], result['special'], result['total']
    evaluation.grade = result['grade']
    if not evaluation.evaluator_id:
        evaluation.evaluator = actor
    evaluation.save()
    log(actor,'supplier_evaluation_draft_saved',evaluation,{'contract_id':str(evaluation.contract_id),'items':evaluation.items,'grade':evaluation.grade})
    return evaluation, result


@transaction.atomic
def confirm_evaluation(actor, evaluation_id):
    actor = need(actor, 'evaluate_supplier')
    evaluation = SupplierEvaluation.objects.select_for_update().get(pk=evaluation_id)
    if evaluation.state == 'confirmed':
        raise ValidationError('该评价已确认')
    if actor.pk == evaluation.evaluator_id:
        raise PermissionDenied('评价人不能确认自己的评价，请由主办部门负责人确认')
    inputs = {row['code']: row for row in evaluation.items}
    result = policy.score_evaluation(evaluation.table, inputs, redistribution_reason=evaluation.redistribution_reason,
                                     duplicate_note=evaluation.duplicate_note, redline=evaluation.redline)
    if result['errors']:
        raise ValidationError('评价还不能确认：' + '；'.join(result['errors']))
    evaluation.state, evaluation.confirmed_by, evaluation.confirmed_at = 'confirmed', actor, timezone.now()
    evaluation.save(update_fields=['state', 'confirmed_by', 'confirmed_at'])
    log(actor, 'supplier_evaluation_confirmed', evaluation, {'total': str(evaluation.total), 'grade': evaluation.grade})
    return evaluation


def needs_rectification(evaluation):
    """制度 6.7：低于60分、高风险出现质量或安全问题、同一问题重复发生的，须形成整改要求。"""
    reasons = []
    if evaluation.total < 60:
        reasons.append('单次评价低于60分')
    risk = evaluation.qualification.risk_level if evaluation.qualification else ''
    weak = [r for r in evaluation.items if r.get('code') in ('G01', 'G02', 'G11') and Decimal(str(r.get('score', 0))) < Decimal(str(r.get('max', 0))) * Decimal('0.7')]
    if risk == 'high' and weak:
        reasons.append('高风险品类出现质量或安全问题')
    return reasons


def open_rectification(actor, supplier, values, evaluation=None, event=None):
    actor = need(actor, 'initiate_supplier_matters', 'manage_supplier_records', 'evaluate_supplier')
    from django.contrib.auth import get_user_model
    reviewer = get_user_model().objects.get(pk=values['reviewer'])
    if reviewer.pk == actor.pk:
        raise ValidationError('复核人应与开具人分开')
    deadline = date.fromisoformat(values['deadline'])
    rect = Rectification.objects.create(supplier=supplier, evaluation=evaluation, event=event, source=values['source'],
                                        facts=text(values.get('facts'), '问题事实及影响'), evidence=text(values.get('evidence'), '证据索引'),
                                        requirement=text(values.get('requirement'), '整改要求'), deadline=deadline,
                                        responsible=text(values.get('responsible'), '供应商责任人', 2, 100), reviewer=reviewer, created_by=actor)
    log(actor, 'rectification_opened', rect, {'deadline': str(deadline), 'source': rect.source})
    return rect


def review_rectification(actor, rect_id, conclusion, note, reply=''):
    actor = fresh_actor(actor)
    rect = Rectification.objects.get(pk=rect_id)
    if actor.pk != rect.reviewer_id:
        raise PermissionDenied('只有指定的复核人可以复核')
    if conclusion not in ('passed', 'more', 'failed'):
        raise ValidationError('请选择复核结论')
    rect.review_conclusion, rect.review_note = conclusion, text(note, '复核意见', 2)
    if reply:
        rect.supplier_reply = reply
    if conclusion in ('passed', 'failed'):
        rect.closed_at = timezone.now()
    rect.save()
    log(actor, 'rectification_reviewed', rect, {'conclusion': conclusion})
    return rect


# --- annual rating, invitations, appeals (附件4、制度5.1、8.6) ----------------------------------------

def record_invitation(actor, supplier, values):
    actor = need(actor, 'initiate_supplier_matters', 'manage_supplier_records')
    reasonable = values.get('reasonable_refusal') == 'yes'
    if reasonable and len((values.get('refusal_reason') or '').strip()) < 2:
        raise ValidationError('合理拒投须写明原因（档期、资质不匹配、需求不清等）')
    return SupplierInvitation.objects.create(supplier=supplier, category_id=values['category'], project=text(values.get('project'), '采购项目', 2, 250),
                                             invited_on=date.fromisoformat(values['invited_on']), effective=values.get('effective', 'yes') == 'yes',
                                             responded=values.get('responded') == 'yes', reasonable_refusal=reasonable,
                                             refusal_reason=(values.get('refusal_reason') or '')[:300], recorded_by=actor)


def rating_inputs(supplier, year, qualification=None):
    evaluations = SupplierEvaluation.objects.filter(supplier=supplier, state='confirmed', rated_year=year).select_related('contract', 'qualification')
    if qualification:
        evaluations = evaluations.filter(qualification=qualification)
    rows = []
    for e in evaluations:
        perf = getattr(e.contract, 'performance', None)
        crosses = bool(perf and perf.start_date and perf.end_date and perf.start_date.year != perf.end_date.year)
        low_one_off = bool(e.qualification and e.qualification.risk_level == 'low' and e.eval_type == 'completion')
        rows.append({'id': str(e.pk), 'contract': e.contract.contract_number, 'score': e.total, 'settlement': e.settlement_in_year,
                     'workload': e.workload, 'crosses_year': crosses, 'one_off_low_risk': low_one_off})
    invitations = SupplierInvitation.objects.filter(supplier=supplier, invited_on__year=year)
    if qualification:
        invitations = invitations.filter(category=qualification.category)
    redline = supplier.performance_events.filter(redline=True, occurred_on__year=year).exists() or evaluations.filter(redline=True).exists()
    return rows, [{'effective': i.effective, 'responded': i.responded, 'reasonable_refusal': i.reasonable_refusal} for i in invitations], redline


@transaction.atomic
def submit_rating(actor, supplier, year, qualification, method, risk_adjustment, facts):
    actor = need(actor, 'manage_supplier_records')
    rows, invitations, redline = rating_inputs(supplier, year, qualification)
    result = policy.annual_rating(rows, method=method, invitations=invitations, redline=redline)
    if result['errors']:
        raise ValidationError('；'.join(result['errors']))
    calculation = {k: v for k, v in result.items() if k != 'rows'}
    calculation['rows'] = [{k: str(v) if isinstance(v, Decimal) else v for k, v in r.items()} for r in result['rows']]
    calculation = {k: str(v) if isinstance(v, Decimal) else v for k, v in calculation.items()}
    rating = AnnualRating.objects.create(supplier=supplier, qualification=qualification, year=year, method=result['method'],
                                         calculation=calculation, score=result['score'], grade=result['grade'],
                                         risk_adjustment=risk_adjustment, facts=facts, created_by=actor, state='submitted')
    approval = submit(actor, 'rating', supplier=supplier, qualification=qualification,
                      title=f'{year}年度评级：{supplier.name}' + (f'（{qualification.category}）' if qualification else '') + f' → {result["grade"]}',
                      facts=facts or '按附件4计算，详见计算过程', payload={'action': 'rating', 'rating': str(rating.pk)})
    rating.approval = approval
    rating.save(update_fields=['approval'])
    return rating


def record_appeal(actor, supplier, values, target_approval=None, target_evaluation=None):
    actor = need(actor, 'manage_supplier_records', 'initiate_supplier_matters')
    notified = date.fromisoformat(values['notified_on'])
    submitted = date.fromisoformat(values['submitted_on'])
    late = submitted > policy.working_days_after(notified, 5)
    appeal = SupplierAppeal.objects.create(supplier=supplier, target_approval=target_approval, target_evaluation=target_evaluation,
                                           notified_on=notified, submitted_on=submitted, request=text(values.get('request'), '申诉请求'),
                                           evidence=values.get('evidence', ''), late=late, recorded_by=actor)
    # 复核应由非原单一评价人员组织：原评价人、原审批人不能处理这次复核。
    excluded = set()
    if target_evaluation:
        excluded |= {target_evaluation.evaluator_id, target_evaluation.confirmed_by_id}
    if target_approval:
        excluded |= set(target_approval.actions.values_list('actor_id', flat=True))
    approval = submit(actor, 'appeal', supplier=supplier, title='申诉复核：' + supplier.name + ('（逾期提出）' if late else ''),
                      facts=appeal.request, payload={'action': 'appeal', 'appeal': str(appeal.pk), 'excluded': [x for x in excluded if x]})
    appeal.approval = approval
    appeal.save(update_fields=['approval'])
    return appeal

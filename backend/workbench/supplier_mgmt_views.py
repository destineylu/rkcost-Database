"""供应商管理（制度 RKWT-WL-ZD001 V2.0）pages: 档案、准入、合同与履约、评价与评级、风险与审批."""
import uuid
from datetime import date
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from backend.suppliers import ai, history, ledger, lifecycle, policy
from backend.suppliers.models import (HISTORY_STATES, MATTERS, RISKS, STATUSES, AnnualRating, ContractPerformance, PerformanceEvent, Rectification, Supplier,
                                      SupplierAdmission, SupplierAppeal, SupplierApproval, SupplierApprovalStep, SupplierCategory,
                                      SupplierContract, SupplierEvaluation, SupplierInvitation, SupplierLicense, SupplierProfile,
                                      SupplierQualification, SupplierStatusChange)
from backend.suppliers.services import scoped_suppliers

EXPECTED = (ValidationError, PermissionDenied, ObjectDoesNotExist, ValueError, ArithmeticError, KeyError)
STATUS_TONES = {'applying': 'muted', 'pending_fix': 'warn', 'trial': 'info', 'effective': 'ok', 'rectifying': 'warn', 'suspended': 'danger',
                'dormant': 'muted', 'exited': 'muted', 'blacklisted': 'danger'}


def view_perm(user):
    if not user.has_perm('suppliers.view_supplier'):
        raise PermissionDenied('没有供应商管理访问权限')


def issue(exc):
    return '；'.join(exc.messages) if isinstance(exc, ValidationError) else str(exc)


def back(request, default):
    target = request.POST.get('back', '')
    return redirect(target if target.startswith('/suppliers/') else default)


def done(request, text, default):
    messages.success(request, text)
    return back(request, default)


def failed(request, exc, default):
    messages.error(request, issue(exc))
    return back(request, default)


def overview_summary(user):
    """Numbers for the overview page; the original dashboard keeps its contract statistics below."""
    if not user.has_perm('suppliers.view_supplier'):
        return {}
    from backend.suppliers.todo import supplier_todos
    counts = dict(SupplierQualification.objects.values_list('status').annotate(n=Count('id')))
    today = date.today()
    expiring = [l for l in SupplierLicense.objects.filter(expires_on__isnull=False) if policy.license_reminder(l, today)]
    return {'policy_status_counts': [(label, counts.get(key, 0), STATUS_TONES[key]) for key, label in STATUSES],
            'policy_suppliers': Supplier.objects.count(), 'policy_qualifications': sum(counts.values()),
            'policy_expiring': len(expiring), 'policy_pending_approvals': SupplierApproval.objects.filter(state='pending').count(),
            'policy_open_rectifications': Rectification.objects.filter(closed_at__isnull=True).count(),
            'policy_todos': supplier_todos(user)[:8], 'policy_chain_missing': [label for key, label in MATTERS if not SupplierApprovalStep.objects.filter(matter=key).exists()],
            **history_overview(user)}


def history_overview(user):
    """历史合同归集 on the overview: counts by state and the suppliers with the most historical contracts.

    Contract counts include automatic links (evidence-backed, not confirmed); amounts are only those of verified
    ledger contracts with their verified supplements, exactly as the contract statistics below.
    """
    from backend.suppliers.services import effective_contracts, supplier_scope
    rows = history.visible(user)
    counts = dict(rows.values_list('state').annotate(n=Count('id')))
    attributed = rows.filter(state__in=('auto', 'confirmed'))
    top = list(attributed.values('supplier_id', 'supplier__name').annotate(n=Count('id')).order_by('-n', 'supplier__name')[:12])
    scope = supplier_scope(user)
    amounts = {}
    for r in effective_contracts({'_supplier_scope': scope} if scope is not None else {}):
        amounts[r['contract'].supplier_id] = amounts.get(r['contract'].supplier_id, 0) + r['effective_amount']
    from backend.suppliers import contract_amounts
    extracted = dict(attributed.filter(amount_state__in=contract_amounts.EXTRACTED).values('supplier_id').annotate(s=Sum('extracted_amount')).values_list('supplier_id', 's'))
    for t in top:
        t['verified_amount'] = amounts.get(t['supplier_id'])
        t['extracted_amount'] = extracted.get(t['supplier_id'])
    return {'history_counts': [(label, counts.get(key, 0), key) for key, label in HISTORY_STATES if counts.get(key)],
            'history_total': sum(counts.values()), 'history_suppliers': attributed.values('supplier_id').distinct().count(),
            'history_top': top, 'history_amounts': contract_amounts.totals(rows.exclude(state__in=('excluded', 'income')))}


# --- 供应商档案 ------------------------------------------------------------------------------------

@login_required
def records(request):
    view_perm(request.user)
    q, status, category = request.GET.get('q', '').strip()[:100], request.GET.get('status', ''), request.GET.get('category', '')
    suppliers = scoped_suppliers(request.user).prefetch_related('qualifications__category', 'licenses').annotate(
        history=Count('historical_contracts', filter=Q(historical_contracts__state__in=('auto', 'confirmed'))))
    from . import document_access as access
    if access.enabled() and not access.is_admin(request.user):
        from .business_scope import complete_suppliers
        suppliers=suppliers.filter(pk__in=complete_suppliers(request.user))
    if request.GET.get('sort') != 'name':
        suppliers = suppliers.order_by('-history', 'name')   # the suppliers we worked with most come first
    if q:
        suppliers = suppliers.filter(Q(name__icontains=q) | Q(unified_credit_code__icontains=q) | Q(supplier_code__icontains=q))
    if status:
        suppliers = suppliers.filter(qualifications__status=status).distinct()
    if category:
        suppliers = suppliers.filter(qualifications__category__code=category).distinct()
    today = date.today()
    rows = []
    for s in suppliers:
        reminders = [r for r in (policy.license_reminder(l, today) for l in s.licenses.all()) if r]
        rows.append({'supplier': s, 'qualifications': list(s.qualifications.all()), 'reminders': len(reminders),
                     'history': s.history, 'from_history': s.supplier_code.startswith('HIS-'),
                     'blacklisted': SupplierProfile.objects.filter(supplier=s, blacklisted=True).exists(),
                     'grade': AnnualRating.objects.filter(supplier=s, state='approved').order_by('-year').first()})
    return render(request, 'workbench/suppliers_mgmt/records.html', {'page': Paginator(rows, 30).get_page(request.GET.get('page')), 'q': q,
                  'status': status, 'category': category, 'statuses': STATUSES, 'categories': SupplierCategory.objects.all(), 'tones': STATUS_TONES})


@login_required
def record(request, supplier_id):
    """Everything about one supplier on one page (制度 9.1)."""
    view_perm(request.user)
    supplier = get_object_or_404(scoped_suppliers(request.user), pk=supplier_id)
    profile = SupplierProfile.objects.filter(supplier=supplier).first()
    today = date.today()
    licenses = [(l, policy.license_reminder(l, today)) for l in supplier.licenses.prefetch_related('categories')]
    contracts = list(supplier.contracts.select_related('project').prefetch_related('evaluations').order_by('-signed_date'))
    from backend.suppliers.models import SupplierQuoteSource
    price_sources = SupplierQuoteSource.objects.filter(supplier=supplier).count()
    qualifications = list(supplier.qualifications.select_related('category'))
    first = qualifications[0] if qualifications else None
    return render(request, 'workbench/suppliers_mgmt/record.html', {
        'supplier': supplier, 'profile': profile, 'licenses': licenses, 'qualifications': qualifications, 'contracts': contracts,
        'projects': sorted({c.project for c in contracts}, key=lambda p: p.name), 'price_sources': price_sources,
        'evaluations': supplier.evaluations.select_related('contract').order_by('-created_at'),
        'ratings': supplier.annual_ratings.select_related('qualification__category'), 'events': supplier.performance_events.select_related('contract')[:30],
        'rectifications': supplier.rectifications.select_related('reviewer'), 'changes': supplier.status_changes.select_related('qualification__category', 'actor', 'approval'),
        'approvals': supplier.approvals.all()[:30], 'invitations': supplier.invitations.select_related('category')[:30],
        'appeals': supplier.appeals.all(), 'trial_checks': [(q, policy.trial_check(q, today)) for q in qualifications if q.status == 'trial'],
        'cooperation': policy.cooperation_warning(supplier, since=first.trial_since if first else None, today=today),
        'last_cooperation': policy.last_cooperation(supplier), 'categories': SupplierCategory.objects.all(), 'risks': RISKS,
        'status_actions': lifecycle.STATUS_ACTIONS, 'tones': STATUS_TONES, 'sensitive': request.user.has_perm('suppliers.view_supplier_sensitive'),
        'users': get_user_model().objects.filter(is_active=True).order_by('username'), 'today': today,
        'history': history.summary(supplier)})


@login_required
@require_POST
def record_action(request, supplier_id):
    """Every change to a supplier's record: direct registration of licences, or an approval matter."""
    view_perm(request.user)
    supplier = get_object_or_404(scoped_suppliers(request.user), pk=supplier_id)
    action = request.POST.get('action')
    home = reverse('workbench:supplier_record', args=[supplier.pk])
    from . import document_access as access
    if access.enabled() and not access.is_admin(request.user):
        for field,model in [('rectification',Rectification),('target_approval',SupplierApproval),('target_evaluation',SupplierEvaluation)]:
            if request.POST.get(field):
                try:valid=model.objects.filter(pk=request.POST[field],supplier=supplier).exists()
                except ValidationError:valid=False
                if not valid:
                    access.audit(request.user,'business_denied',route='supplier_record_action',field=field)
                    raise PermissionDenied('操作对象不属于当前授权供应商')
    try:
        if action == 'license':
            lifecycle.need(request.user, 'manage_supplier_records')
            license = SupplierLicense.objects.create(
                supplier=supplier, license_type=lifecycle.text(request.POST.get('license_type'), '证照名称', 2, 120), number=request.POST.get('number', '')[:120],
                issuer=request.POST.get('issuer', '')[:200], issued_on=ledger.parse_date(request.POST.get('issued_on')), expires_on=ledger.parse_date(request.POST.get('expires_on')),
                is_key=request.POST.get('is_key') == 'yes', file_reference=request.POST.get('file_reference', '')[:500],
                review_state='verified' if request.POST.get('verified') == 'yes' else 'pending', verified_on=date.today() if request.POST.get('verified') == 'yes' else None,
                responsible=request.user, source_note=request.POST.get('source_note', '')[:300])
            license.categories.set(SupplierCategory.objects.filter(code__in=request.POST.getlist('categories')))
            lifecycle.log(request.user, 'supplier_license_registered', license, {'type': license.license_type, 'expires_on': str(license.expires_on or '')})
            return done(request, '证照已登记。', home + '#licenses')
        if action == 'change':
            keys = lifecycle.SUPPLIER_FIELDS + lifecycle.PROFILE_FIELDS
            approval = lifecycle.request_profile_change(request.user, supplier, {k: request.POST.get(k, '') for k in keys if k in request.POST}, request.POST.get('facts', ''))
            return done(request, f'信息变更已提交审批（{approval.title}），批准后更新并保留历史版本。', home)
        if action == 'qualification':
            category = SupplierCategory.objects.get(code=request.POST.get('category'))
            if SupplierQualification.objects.filter(supplier=supplier, category=category).exists():
                raise ValidationError('该供应商已有这个品类资格')
            lifecycle.submit(request.user, 'qualification', supplier=supplier, title=f'品类资格调整：{supplier.name} 增加 {category}',
                             facts=request.POST.get('facts', ''), payload={'action': 'add_qualification', 'category': category.pk, 'risk_level': request.POST.get('risk_level') or category.default_risk,
                                                                          'service_area': request.POST.get('service_area', ''), 'lead_department': category.lead_department, 'to': 'trial'})
            return done(request, '品类资格调整已提交审批。', home)
        if action == 'status':
            kind = request.POST.get('kind')
            if kind not in lifecycle.STATUS_ACTIONS:
                raise ValidationError('请选择状态事项')
            approval = lifecycle.request_status(request.user, supplier, request.POST.getlist('qualifications'), kind, request.POST.get('facts', ''),
                                                temporary=request.POST.get('temporary') == 'yes', blacklist_until=request.POST.get('blacklist_until') or None,
                                                blacklist_scope=request.POST.get('blacklist_scope', ''))
            return done(request, f'已提交：{approval.title}' + ('；已先行临时暂停' if request.POST.get('temporary') == 'yes' else ''), home)
        if action == 'invitation':
            lifecycle.record_invitation(request.user, supplier, request.POST)
            return done(request, '邀请及响应已登记。', home + '#invitations')
        if action == 'event':
            lifecycle.record_event(request.user, supplier, request.POST)
            return done(request, '履约事件已登记。', home + '#events')
        if action == 'rectification':
            evaluation = SupplierEvaluation.objects.filter(pk=request.POST.get('evaluation'), supplier=supplier).first() if request.POST.get('evaluation') else None
            lifecycle.open_rectification(request.user, supplier, request.POST, evaluation=evaluation)
            return done(request, '整改要求已开具。', home + '#rectifications')
        if action == 'review_rectification':
            lifecycle.review_rectification(request.user, request.POST.get('rectification'), request.POST.get('conclusion'), request.POST.get('note', ''), request.POST.get('reply', ''))
            return done(request, '整改复核已记录。', home + '#rectifications')
        if action == 'appeal':
            target_approval = SupplierApproval.objects.filter(pk=request.POST.get('target_approval'), supplier=supplier).first() if request.POST.get('target_approval') else None
            target_evaluation = SupplierEvaluation.objects.filter(pk=request.POST.get('target_evaluation'), supplier=supplier).first() if request.POST.get('target_evaluation') else None
            appeal = lifecycle.record_appeal(request.user, supplier, request.POST, target_approval, target_evaluation)
            return done(request, '申诉已登记并提交复核' + ('（超过五个工作日，已标注逾期）' if appeal.late else '') + '。', home)
        raise ValidationError('操作无效')
    except EXPECTED as exc:
        return failed(request, exc, home)


# --- 准入管理 ---------------------------------------------------------------------------------------

@login_required
def admissions(request):
    view_perm(request.user)
    return render(request, 'workbench/suppliers_mgmt/admissions.html', {'admissions': __import__('backend.workbench.admission_scope',fromlist=['visible']).visible(request.user).prefetch_related('categories')[:100],
                  'trial': [(q, policy.trial_check(q)) for q in SupplierQualification.objects.filter(status='trial',supplier__in=__import__('backend.workbench.business_scope',fromlist=['complete_suppliers']).complete_suppliers(request.user) if __import__('backend.workbench.admission_scope',fromlist=['limited']).limited(request.user) else Supplier.objects.all()).select_related('supplier', 'category')[:50]]})


ADMISSION_BASIC = ('service_area', 'source', 'recommender', 'legal_representative', 'actual_controller', 'contact_name', 'contact_phone',
                   'registered_address', 'office_address', 'established_on', 'tax_info', 'bank_name', 'bank_account', 'internal_code_reason')


@login_required
@require_http_methods(['GET', 'POST'])
@transaction.atomic
def admission(request, admission_id=None):
    view_perm(request.user)
    item = get_object_or_404(SupplierAdmission.objects.select_for_update() if request.method=='POST' else SupplierAdmission.objects.all(), pk=admission_id) if admission_id else None
    from . import admission_scope as scope
    secure=scope.limited(request.user)
    if item and secure:scope.require_item(request.user,item)
    if request.method == 'POST' and secure and request.POST.get('action') in ('return_for_correction','check_documents'):
        if item is None:raise PermissionDenied('申请不存在')
        try:scope.review_documents(request.user,item,request.POST['action'],request.POST.get('review_note',''))
        except ValidationError as exc:messages.error(request,issue(exc))
        return redirect('workbench:supplier_admission',admission_id=item.pk)
    if request.method=='POST' and secure and item:scope.require_item(request.user,item,write=True)
    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        try:
            lifecycle.need(request.user, 'initiate_supplier_matters', 'manage_supplier_records')
            scoped=scope.build_scope(request.user,request.POST,item) if secure else None
            if item is None:
                item = SupplierAdmission(created_by=request.user)
            if secure:item.basic={**item.basic,scope.KEY:scoped}
            if item.state != 'draft':
                raise ValidationError('已提交的准入申请不能修改')
            if action == 'ai':
                documents = []
                if secure:
                    from .reviewed_uploads import checked
                    from . import document_access as access
                    for uid in scoped['uploads']:
                        upload,path=checked(request.user,uid,scoped['project'])
                        access.require(request.user,'ai',upload.occurrence)
                        documents.append((upload.filename,ai.file_text(path)))
                for upload in request.FILES.getlist('documents')[:8]:
                    path = ai.store_upload(upload)
                    documents.append((upload.name, ai.file_text(path)))
                if not documents:
                    raise ValidationError('请先选择营业执照、资质证书、业绩证明等文件（Word、PDF文字版、Excel）')
                if item._state.adding:
                    item.name = request.POST.get('name', '').strip() or '（待识别）'
                    item.save()
                item.ai_extraction = ai.extract_admission(documents)
                fields = item.ai_extraction['fields']
                if item.name in ('', '（待识别）') and fields.get('name', {}).get('found'):
                    item.name = fields['name']['value'][:200]
                if not item.unified_credit_code and fields.get('unified_credit_code', {}).get('found'):
                    item.unified_credit_code = fields['unified_credit_code']['value'][:18]
                for key in ('legal_representative', 'registered_address', 'established_on', 'actual_controller', 'contact_name', 'contact_phone'):
                    if fields.get(key, {}).get('found') and not item.basic.get(key):
                        item.basic[key] = fields[key]['value']
                item.save()
                messages.success(request, 'AI 已读取文件并预填了在原文中找到的信息，请逐项核对；原文中找不到的不预填。')
                return redirect('workbench:supplier_admission', admission_id=item.pk)
            item.name = lifecycle.text(request.POST.get('name'), '供应商名称', 2, 200)
            item.unified_credit_code = request.POST.get('unified_credit_code', '').strip()[:18]
            item.basic = {k: request.POST.get(k, '').strip() for k in ADMISSION_BASIC}
            if secure:item.basic[scope.KEY]=scoped
            item.prequal = {key: {'result': request.POST.get('pq_' + key, ''), 'evidence': request.POST.get('pqe_' + key, '').strip()} for key, _, _ in lifecycle.PREQUAL_ITEMS}
            item.prequal['opinion'] = request.POST.get('pq_opinion', '')
            item.verification = {'method': request.POST.get('v_method', ''), 'when_where': request.POST.get('v_when', ''), 'team': request.POST.get('v_team', ''),
                                 'conclusion': request.POST.get('v_conclusion', ''),
                                 'items': {key: {'result': request.POST.get('vi_' + key, ''), 'evidence': request.POST.get('vie_' + key, '')} for key, _ in lifecycle.VERIFY_ITEMS}}
            item.exception = {k: request.POST.get('ex_' + k, '').strip() for k in ('type', 'reason', 'scope', 'plan', 'until')}
            item.risk_level = request.POST.get('risk_level', '')
            item.conclusion = request.POST.get('conclusion', '')
            item.documents_due = ledger.parse_date(request.POST.get('documents_due'))
            if request.POST.get('supplier'):
                if secure:
                    from .business_scope import require_supplier
                    require_supplier(request.user,request.POST['supplier'])
                item.supplier = Supplier.objects.get(pk=request.POST['supplier'])
            item.save()
            item.categories.set(SupplierCategory.objects.filter(code__in=request.POST.getlist('categories')))
            if secure and scoped.get('reviewed_data_sha256') and scoped['reviewed_data_sha256']!=scope.data_digest(item):
                scoped['status']='draft';scoped.pop('reviewed_data_sha256',None)
                item.basic={**item.basic,scope.KEY:scoped};item.save(update_fields=['basic','updated_at'])
            lifecycle.log(request.user,'admission_draft_saved',item,{'project':scoped['project'] if scoped else None})
            if secure and action=='request_review':
                scoped['status']='awaiting_documents_review'
                item.basic={**item.basic,scope.KEY:scoped};item.save(update_fields=['basic','updated_at'])
                lifecycle.log(request.user,'admission_documents_submitted',item,{'scope':scoped})
                messages.success(request,'已提交独立资料复核；正式入库审批仍按公司授权链执行。')
                return redirect('workbench:supplier_admission',admission_id=item.pk)
            if action == 'submit':
                approval = lifecycle.submit_admission(request.user, item.pk)
                messages.success(request, f'已提交审批：{approval.title}')
            else:
                checks = lifecycle.admission_checks(item)
                messages.success(request, '已保存。' + (f"还缺 {len(checks['missing'])} 项，见下方检查结果。" if checks['missing'] else '检查通过，可以提交审批。'))
            return redirect('workbench:supplier_admission', admission_id=item.pk)
        except PermissionDenied:
            from . import document_access as access
            access.audit(request.user,'admission_write_denied',admission_id=str(item.pk) if item else '')
            raise
        except EXPECTED as exc:
            messages.error(request, issue(exc), extra_tags='model' if action == 'ai' else '')
            if item is not None and not item._state.adding:
                return redirect('workbench:supplier_admission', admission_id=item.pk)
            item = None
    checks = scope.safe_checks(request.user,lifecycle.admission_checks(item)) if item and item.pk else None
    return render(request, 'workbench/suppliers_mgmt/admission.html', {
        'item': item, 'checks': checks, 'categories': SupplierCategory.objects.all(), 'risks': RISKS, 'prequal_items': lifecycle.PREQUAL_ITEMS,
        'verify_items': lifecycle.VERIFY_ITEMS, 'verify_methods': lifecycle.VERIFY_METHODS, 'exceptions': lifecycle.EXCEPTIONS,
        'selected': set(item.categories.values_list('code', flat=True)) if item and item.pk else set(),
        'suppliers': __import__('backend.workbench.business_scope',fromlist=['complete_suppliers']).complete_suppliers(request.user) if secure else Supplier.objects.all(),
        'editable':(item is None or item.state=='draft') and (not secure or item is None or item.created_by_id==request.user.pk),
        'secure_admission':secure,'admission_scope':scope.scope_of(item) if item else {},
        'scope_status_label':{'draft':'草稿','awaiting_documents_review':'待独立资料复核','needs_correction':'待补正','documents_checked':'资料已复核'}.get(scope.scope_of(item).get('status'),'草稿') if item else '草稿',
        'scope_project_name':__import__('backend.core.models',fromlist=['CaseCluster']).CaseCluster.objects.filter(pk=scope.scope_of(item).get('project')).values_list('name',flat=True).first() if secure and item else '',
        'scope_uploads':__import__('backend.workbench.reviewed_uploads',fromlist=['approved']).approved(request.user) if secure else [],
        'scope_reviewers':[u for u in get_user_model().objects.filter(is_active=True).exclude(pk=request.user.pk) if u.has_perms(['suppliers.view_supplier','suppliers.manage_supplier_records'])] if secure else [],
        'can_review_documents':bool(secure and item and request.user.pk in scope.scope_of(item).get('reviewers',[]) and item.created_by_id!=request.user.pk and scope.scope_of(item).get('status')=='awaiting_documents_review'),
        'sensitive': request.user.has_perm('suppliers.view_supplier_sensitive')})


# --- 合同与履约 -------------------------------------------------------------------------------------

@login_required
def performance(request):
    view_perm(request.user)
    q = request.GET.get('q', '').strip()[:100]
    contracts = SupplierContract.objects.filter(supplier__in=scoped_suppliers(request.user)).exclude(record_state='void').select_related('supplier', 'project')
    events=PerformanceEvent.objects.select_related('supplier','contract')
    from . import document_access as access
    if access.enabled() and not access.is_admin(request.user):
        from .business_scope import ledger_ids,complete_suppliers
        allowed=ledger_ids(request.user)
        contracts=contracts.filter(pk__in=allowed)
        events=events.filter(Q(contract_id__in=allowed)|Q(contract__isnull=True,supplier__in=complete_suppliers(request.user)))
    if q:
        contracts = contracts.filter(Q(contract_number__icontains=q) | Q(title__icontains=q) | Q(supplier__name__icontains=q))
    rows = []
    for c in contracts.order_by('-signed_date'):
        perf = ContractPerformance.objects.filter(contract=c).select_related('qualification__category').first()
        rows.append({'contract': c, 'perf': perf, 'events': c.performance_events.count(), 'evaluated': c.evaluations.filter(state='confirmed').count(),
                     'due': bool(perf and perf.evaluation_due and perf.evaluation_due <= date.today() and not c.evaluations.filter(state='confirmed').exists())})
    return render(request, 'workbench/suppliers_mgmt/performance.html', {'page': Paginator(rows, 30).get_page(request.GET.get('page')), 'q': q,
                  'events': events[:20]})


@login_required
@require_http_methods(['GET', 'POST'])
def contract_performance(request, contract_id):
    view_perm(request.user)
    contract = get_object_or_404(SupplierContract.objects.filter(supplier__in=scoped_suppliers(request.user)), pk=contract_id)
    perf = ContractPerformance.objects.filter(contract=contract).first()
    from . import document_access as access
    qualifications=contract.supplier.qualifications.select_related('category')
    if access.enabled() and not access.is_admin(request.user):
        from .business_scope import complete_suppliers
        if not complete_suppliers(request.user).filter(pk=contract.supplier_id).exists():
            qualifications=qualifications.filter(pk=perf.qualification_id if perf else None)
        if request.method=='POST' and request.POST.get('qualification'):
            try:valid=qualifications.filter(pk=request.POST['qualification']).exists()
            except ValidationError:valid=False
            if not valid:
                access.audit(request.user,'business_denied',route='contract_performance',contract_id=str(contract.pk))
                raise PermissionDenied('资质不在当前合同可用范围')
    if request.method == 'POST':
        try:
            keys = ('qualification', 'service_scope', 'start_date', 'end_date', 'warranty_until', 'owner_name', 'evaluation_due')
            lifecycle.register_contract(request.user, contract, {k: request.POST.get(k, '').strip() for k in keys})
            messages.success(request, '合同履约信息已登记。')
            return redirect('workbench:supplier_contract_performance', contract_id=contract.pk)
        except EXPECTED as exc:
            messages.error(request, issue(exc))
    return render(request, 'workbench/suppliers_mgmt/contract.html', {'contract': contract, 'perf': perf,
                  'qualifications': qualifications, 'events': contract.performance_events.all(),
                  'evaluations': contract.evaluations.all()})


# --- 评价与评级 -------------------------------------------------------------------------------------

@login_required
def evaluations(request):
    view_perm(request.user)
    year = request.GET.get('year', '')
    from . import document_access as access
    evaluations=SupplierEvaluation.objects.select_related('supplier','contract')
    ratings=AnnualRating.objects.select_related('supplier','qualification__category')
    if access.enabled() and not access.is_admin(request.user):
        from .business_scope import ledger_ids, complete_suppliers
        evaluations=evaluations.filter(contract_id__in=ledger_ids(request.user))
        ratings=ratings.filter(supplier__in=complete_suppliers(request.user))
    return render(request, 'workbench/suppliers_mgmt/evaluations.html', {
        'evaluations': evaluations[:100],
        'ratings': ratings[:100],
        'suppliers': Supplier.objects.filter(pk__in=evaluations.filter(state='confirmed').values('supplier_id')).distinct(), 'year': year or str(date.today().year - 1)})


@login_required
@require_http_methods(['GET', 'POST'])
def evaluation_new(request):
    view_perm(request.user)
    contracts = SupplierContract.objects.filter(supplier__in=scoped_suppliers(request.user)).exclude(record_state='void').select_related('supplier')
    from . import document_access as access
    if access.enabled() and not access.is_admin(request.user):
        from .business_scope import ledger_ids
        contracts=contracts.filter(pk__in=ledger_ids(request.user))
        if request.method=='POST':
            try:valid=contracts.filter(pk=request.POST.get('contract')).exists()
            except ValidationError:valid=False
            if not valid:
                access.audit(request.user,'business_denied',route='evaluation_new')
                raise PermissionDenied('评价合同不在授权范围')
    if request.method == 'POST':
        try:
            lifecycle.need(request.user, 'evaluate_supplier')
            contract = contracts.get(pk=request.POST.get('contract'))
            perf = ContractPerformance.objects.filter(contract=contract).select_related('qualification__category').first()
            qualification = perf.qualification if perf and perf.qualification else None
            table = request.POST.get('table') or (qualification.category.evaluation_table if qualification else '')
            if table not in policy.SPECIAL:
                raise ValidationError('请选择与合同主要采购内容相符的专项评价表（4.1—4.6）')
            evaluation = SupplierEvaluation.objects.create(supplier=contract.supplier, contract=contract, qualification=qualification, table=table,
                                                           eval_type=request.POST.get('eval_type') or 'completion', period=request.POST.get('period') or str(date.today().year),
                                                           rated_year=date.today().year, evaluator=request.user)
            lifecycle.log(request.user,'supplier_evaluation_create',evaluation,{'contract_id':str(contract.pk)})
            return redirect('workbench:supplier_evaluation', evaluation_id=evaluation.pk)
        except EXPECTED as exc:
            messages.error(request, issue(exc))
    return render(request, 'workbench/suppliers_mgmt/evaluation_new.html', {'contracts': contracts[:500], 'selected': request.GET.get('contract', ''),
                  'tables': policy.SPECIAL, 'table_labels': dict((k, v) for k, v in [('4.1', '物资及设备采购类'), ('4.2', '工程施工类'), ('4.3', '设备维保及技术服务类'),
                                                                                         ('4.4', '设计咨询类'), ('4.5', '营销策划类'), ('4.6', '行政人事及其他专业服务类')])})


def evaluation_inputs(request, table):
    inputs = {}
    for row in policy.indicator_rows(table):
        code = row['code']
        inputs[code] = {'level': request.POST.get('level_' + code, ''), 'value': request.POST.get('value_' + code, '').strip(),
                        'evidence': request.POST.get('evidence_' + code, ''), 'issue': request.POST.get('issue_' + code, ''),
                        'na': request.POST.get('na_' + code) == 'yes', 'max': request.POST.get('max_' + code, '').strip() or None,
                        'major_error': request.POST.get('major_' + code) == 'yes'}
    return inputs


@login_required
@require_http_methods(['GET', 'POST'])
def evaluation(request, evaluation_id):
    view_perm(request.user)
    item = get_object_or_404(SupplierEvaluation.objects.select_related('supplier', 'contract', 'qualification__category'), pk=evaluation_id)
    result = None
    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        try:
            if action == 'ai':
                from . import document_access as access
                if access.enabled():
                    from backend.core.models import ContractVersion
                    from .business_scope import complete_suppliers
                    if not complete_suppliers(request.user,'ai').filter(pk=item.supplier_id).exists():raise PermissionDenied('评价涉及的供应商资料未完整授予AI读取')
                    from .document_business import require_contract
                    version=ContractVersion.objects.filter(supplier_contract=item.contract).first()
                    if not version:raise PermissionDenied('合同来源不可用')
                    require_contract(request.user,version.pk,'ai')
                lifecycle.need(request.user, 'evaluate_supplier')
                item.ai_suggestion = ai.evaluation_suggestion(item)
                item.save(update_fields=['ai_suggestion'])
                messages.success(request, 'AI 已整理证据和建议档位，显示在各项指标下方；请评价人自行判断后填写。')
                return redirect('workbench:supplier_evaluation', evaluation_id=item.pk)
            if action == 'confirm':
                lifecycle.confirm_evaluation(request.user, item.pk)
                reasons = lifecycle.needs_rectification(SupplierEvaluation.objects.get(pk=item.pk))
                messages.success(request, '评价已确认。' + ('需形成整改要求：' + '、'.join(reasons) + '，请在供应商档案中开具整改。' if reasons else ''))
                return redirect('workbench:supplier_evaluation', evaluation_id=item.pk)
            item, result = lifecycle.save_evaluation(request.user, item, evaluation_inputs(request, item.table), request.POST)
            messages.success(request, '已保存并试算。' + ('还有问题需要处理，见下方。' if result['errors'] else '可以交由负责人确认。'))
        except EXPECTED as exc:
            messages.error(request, issue(exc), extra_tags='model' if action == 'ai' else '')
    stored = {row['code']: row for row in item.items}
    rows = []
    for row in policy.indicator_rows(item.table):
        row.update({k: v for k, v in stored.get(row['code'], {}).items() if k not in ('name', 'group', 'quant', 'evidence_hint')})
        row['ai'] = (item.ai_suggestion.get('items') or {}).get(row['code']) if item.ai_suggestion else None
        row['quant_label'] = policy.QUANT_LABELS.get(row['quant'], '')
        rows.append(row)
    if result is None and item.items:
        result = policy.score_evaluation(item.table, stored, redistribution_reason=item.redistribution_reason, duplicate_note=item.duplicate_note, redline=item.redline)
    return render(request, 'workbench/suppliers_mgmt/evaluation.html', {'item': item, 'rows': rows, 'result': result, 'levels': policy.LEVELS,
                  'editable': item.state == 'draft', 'can_confirm': item.state == 'draft' and request.user.pk != item.evaluator_id and request.user.has_perm('suppliers.evaluate_supplier'),
                  'rectification_reasons': lifecycle.needs_rectification(item) if item.state == 'confirmed' else []})


@login_required
@require_http_methods(['GET', 'POST'])
def rating(request):
    """附件4: the program calculates; the 供应商管理员 submits it for approval."""
    view_perm(request.user)
    supplier = get_object_or_404(Supplier, pk=request.GET.get('supplier') or request.POST.get('supplier'))
    year = int(request.GET.get('year') or request.POST.get('year') or date.today().year - 1)
    qualification = supplier.qualifications.filter(pk=request.GET.get('qualification') or request.POST.get('qualification')).first() if (request.GET.get('qualification') or request.POST.get('qualification')) else None
    method = request.GET.get('method') or request.POST.get('method') or 'auto'
    rows, invitations, redline = lifecycle.rating_inputs(supplier, year, qualification)
    result = policy.annual_rating(rows, method=method, invitations=invitations, redline=redline)
    if request.method == 'POST':
        try:
            facts = request.POST.get('facts', '')
            if method in ('equal', 'workload') and len(facts.strip()) < 8:
                raise ValidationError('等权或工作量方式须由主办部门提出、写明理由，并按附件6授权确认（附件4第5点）')
            lifecycle.submit_rating(request.user, supplier, year, qualification, method, request.POST.get('risk_adjustment', 'keep'), facts)
            messages.success(request, f'{year}年度评级已提交审批。')
            return redirect('workbench:supplier_evaluations')
        except EXPECTED as exc:
            messages.error(request, issue(exc))
    return render(request, 'workbench/suppliers_mgmt/rating.html', {'supplier': supplier, 'year': year, 'qualification': qualification, 'method': method,
                  'result': result, 'qualifications': supplier.qualifications.select_related('category')})


# --- 风险与审批 -------------------------------------------------------------------------------------

@login_required
def approvals(request):
    view_perm(request.user)
    state = request.GET.get('state', 'pending')
    from .pending_scope import supplier_objects
    items = supplier_objects(SupplierApproval,request.user).select_related('supplier', 'initiated_by')
    if state in ('pending', 'approved', 'rejected', 'withdrawn'):
        items = items.filter(state=state)
    mine = [a for a in supplier_objects(SupplierApproval,request.user).filter(state='pending') if lifecycle.can_act(request.user, a)]
    return render(request, 'workbench/suppliers_mgmt/approvals.html', {
        'items': items[:100], 'mine': mine, 'state': state,
        'chains': [(key, label, lifecycle.chain(key)) for key, label in MATTERS],
        'changes': supplier_objects(SupplierStatusChange,request.user).select_related('supplier', 'qualification__category', 'actor')[:30],
        'rectifications': supplier_objects(Rectification,request.user).filter(closed_at__isnull=True).select_related('supplier', 'reviewer'),
        'appeals': supplier_objects(SupplierAppeal,request.user).select_related('supplier')[:30], 'today': date.today()})


@login_required
@require_http_methods(['GET', 'POST'])
def approval(request, approval_id):
    view_perm(request.user)
    item = get_object_or_404(SupplierApproval.objects.select_related('supplier', 'initiated_by', 'reviewed_by'), pk=approval_id)
    if request.method == 'POST':
        try:
            if request.POST.get('action') == 'notify':
                lifecycle.mark_notified(request.user, item.pk, ledger.parse_date(request.POST.get('notified_on')) or date.today())
                messages.success(request, '已登记通知供应商。')
            else:
                item = lifecycle.act(request.user, item.pk, request.POST.get('decision'), request.POST.get('comment', ''))
                messages.success(request, {'approved': '已批准并执行。', 'rejected': '已记录不同意。', 'withdrawn': '已撤回。'}.get(item.state, '已记录。'))
            return redirect('workbench:supplier_approval', approval_id=item.pk)
        except EXPECTED as exc:
            messages.error(request, issue(exc))
    stage = lifecycle.waiting_for(item)
    related = {'admission': SupplierAdmission.objects.filter(approval=item).first(), 'rating': AnnualRating.objects.filter(approval=item).first()}
    return render(request, 'workbench/suppliers_mgmt/approval.html', {'item': item, 'stage': stage, 'can_act': lifecycle.can_act(request.user, item),
                  'actions': item.actions.select_related('actor'), 'related': related, 'qualifications': SupplierQualification.objects.filter(pk__in=item.payload.get('qualifications', [])).select_related('category')})


def chain_log(actor, action, matter, snapshot):
    from backend.suppliers.models import SupplierChangeLog
    SupplierChangeLog.objects.create(actor=actor, action=action, object_type='SupplierApprovalStep',
                                     object_id=uuid.uuid5(uuid.NAMESPACE_URL, 'supplier-approval-chain:' + matter), snapshot=snapshot)


@login_required
@require_http_methods(['GET', 'POST'])
def approval_settings(request):
    """附件6 审批层级：只能由管理员按公司授权文件配置；系统不预设任何层级。"""
    view_perm(request.user)
    can = request.user.is_superuser or request.user.has_perm('suppliers.configure_supplier_approvals')
    if request.method == 'POST':
        try:
            if not can:
                raise PermissionDenied('只有管理员可以配置审批流程')
            matter = request.POST.get('matter')
            if matter not in dict(MATTERS):
                raise ValidationError('事项无效')
            if request.POST.get('action') == 'clear':
                if SupplierApproval.objects.filter(matter=matter, state='pending').exists():
                    raise ValidationError('该事项有审批中的单据，不能清空流程（审批中的单据按提交时的流程处理）')
                SupplierApprovalStep.objects.filter(matter=matter).delete()
                chain_log(request.user, 'supplier_chain_cleared', matter, {'matter': matter})
            else:
                group = Group.objects.get(pk=request.POST.get('group'))
                order = SupplierApprovalStep.objects.filter(matter=matter).count() + 1
                step = SupplierApprovalStep.objects.create(matter=matter, order=order, label=lifecycle.text(request.POST.get('label'), '环节名称', 2, 100), group=group,
                                                           authority_reference=lifecycle.text(request.POST.get('authority_reference'), '授权文件依据', 4, 300))
                chain_log(request.user, 'supplier_chain_step_added', matter, {'matter': matter, 'order': order, 'group': group.name, 'reference': step.authority_reference})
            messages.success(request, '审批流程已更新。')
            return redirect('workbench:supplier_approval_settings')
        except EXPECTED as exc:
            messages.error(request, issue(exc))
    return render(request, 'workbench/suppliers_mgmt/approval_settings.html', {'chains': [(key, label, lifecycle.chain(key)) for key, label in MATTERS],
                  'groups': Group.objects.order_by('name'), 'can': can})


@login_required
@require_http_methods(['GET', 'POST'])
def cleanup(request):
    """制度 11.2 存量清理：程序给建议，管理员逐个提交附件6审批。"""
    view_perm(request.user)
    if request.method == 'POST':
        done_count, errors = 0, []
        for supplier_id in request.POST.getlist('selected')[:50]:
            try:
                supplier = Supplier.objects.get(pk=supplier_id)
                kind = request.POST.get('kind_' + supplier_id)
                if kind not in ('transition', 'pending_fix', 'dormant'):
                    raise ValidationError('没有可提交的过渡处理')
                lifecycle.request_status(request.user, supplier, [str(q.pk) for q in supplier.qualifications.all()], kind,
                                         request.POST.get('facts', '') or '制度第11.2条存量清理：按清理表核对材料与合作情况后提出')
                done_count += 1
            except EXPECTED as exc:
                errors.append(f'{supplier_id[:8]}：{issue(exc)}')
        if done_count:
            messages.success(request, f'已提交 {done_count} 个过渡处理审批。')
        for text in errors[:8]:
            messages.error(request, text)
        return redirect('workbench:supplier_cleanup')
    return render(request, 'workbench/suppliers_mgmt/cleanup.html', {'rows': ledger.transition_rows()})


@login_required
@require_http_methods(['GET', 'POST'])
def ledger_page(request):
    view_perm(request.user)
    if request.GET.get('export') == 'xlsx':
        response = HttpResponse(ledger.export_workbook(sensitive=request.user.has_perm('suppliers.view_supplier_sensitive')),
                                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = f'attachment; filename="supplier-ledger-{date.today()}.xlsx"'
        return response
    report = None
    if request.method == 'POST' and request.POST.get('action') == 'business':
        business_import(request)
        return redirect('workbench:supplier_ledger')
    if request.method == 'POST':
        try:
            upload = request.FILES.get('file')
            if not upload:
                raise ValidationError('请选择附件5格式的 .xlsx 台账')
            report = ledger.import_workbook(request.user, upload)
            messages.success(request, f"导入完成：新建主体 {len(report['created'])} 个、品类资格 {report['qualifications']} 项、证照 {report['licenses']} 张。")
        except EXPECTED as exc:
            messages.error(request, issue(exc))
    from backend.suppliers.spreadsheet_import import KIND_LABELS
    return render(request, 'workbench/suppliers_mgmt/ledger.html', {'report': report, 'sheets': ledger.SHEETS, 'categories': SupplierCategory.objects.all(),
                                                                    'business_kinds': KIND_LABELS})


def business_import(request):
    """Supplier, project, contract, supplement and quotation-link ledgers from the Excel/CSV templates.

    Validated row by row in one transaction: any bad row rolls back the whole batch. Existing
    records are never overwritten, imported contracts start as drafts, every record is logged.
    """
    from backend.suppliers.spreadsheet_import import KIND_LABELS, batch_allowed, import_file
    if not batch_allowed(request.user):
        raise PermissionDenied('限定供应商范围的账号不能执行跨供应商批量导入')
    kind = request.POST.get('kind', '')
    upload = request.FILES.get('file')
    try:
        if upload is None:
            raise ValueError('请选择 .xlsx 或 .csv 台账')
        result = import_file(upload, kind, request.user)
        messages.success(request, f"{dict(KIND_LABELS)[kind]}导入成功：新增 {result['created']} 条，原有记录未被覆盖。")
    except Exception as exc:  # The importer reports every validation problem as an exception; nothing was saved.
        messages.error(request, f'导入失败：{str(exc)[:300]}。整批已回滚，没有保存任何记录。')

"""供应商管理 → 历史合同归集: de-duplicated historical contracts, their supplier attribution and batch confirmation."""
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from backend.suppliers import history
from backend.suppliers.models import AMOUNT_STATES as AMOUNT_LABELS, HISTORY_STATES, Supplier, SupplierChangeLog
from backend.suppliers.services import supplier_scope

from .supplier_mgmt_views import EXPECTED, issue, view_perm
from .pending_scope import historical_rows, limited, native_sources

TONES = {'auto': 'info', 'pending': 'warn', 'conflict': 'danger', 'unidentified': 'muted', 'income': 'muted', 'confirmed': 'ok', 'excluded': 'muted'}


def visible_history(user):
    return historical_rows(user,history.visible(user))


def selected_supplier(user,raw_id):
    if not raw_id:return None
    if limited(user):
        return Supplier.objects.filter(pk__in=visible_history(user).values('supplier_id')).filter(pk=raw_id).first()
    return Supplier.objects.filter(pk=raw_id).first()


def selected_rows(request,rows):
    ids=request.POST.getlist('ids')
    try:
        targets=list(rows.filter(pk__in=ids))
    except ValidationError:
        raise PermissionDenied('历史合同编号无效') from None
    if limited(request.user) and len(targets)!=len(set(ids)):
        raise PermissionDenied('存在未授权历史合同，不处理该批次')
    return targets


def can_review(user):
    return user.has_perm('suppliers.review_business_master') and supplier_scope(user) is None


def filtered(request, rows):
    state = request.GET.get('state', '')
    if state in dict(HISTORY_STATES):
        rows = rows.filter(state=state)
    supplier = request.GET.get('supplier', '')
    if supplier:
        rows = rows.filter(supplier_id=supplier)
    for term in request.GET.get('q', '').split()[:5]:
        rows = rows.filter(Q(title__icontains=term) | Q(code__icontains=term) | Q(folder__icontains=term) | Q(supplier__name__icontains=term)
                           | Q(parties__icontains=term))
    return rows


@login_required
@require_http_methods(['GET', 'POST'])
def index(request):
    view_perm(request.user)
    reviewer = can_review(request.user)
    if request.method == 'POST':
        if not reviewer:
            raise PermissionDenied('需要内部业务主数据审核权限')
        return act(request)
    visible = visible_history(request.user)
    counts = Counter(visible.values_list('state', flat=True))
    rows = filtered(request, visible).order_by('state', '-code', 'folder')
    # The suppliers with automatically attributed contracts, for confirming one supplier's contracts at once.
    by_supplier = Counter(visible.filter(state='auto').values_list('supplier_id', flat=True))
    names = {s.pk: s for s in Supplier.objects.filter(pk__in=by_supplier)}
    batches = sorted(((names[k], n) for k, n in by_supplier.items() if k in names), key=lambda x: (-x[1], x[0].name))
    page = Paginator(rows, 50).get_page(request.GET.get('page'))
    for row in history.decorate(list(page.object_list)):
        row.tone = TONES[row.state]
        row.amount_tone = AMOUNT_TONES.get(row.amount_state, 'muted')
    from backend.suppliers import contract_amounts
    return render(request, 'workbench/suppliers_mgmt/history.html', {
        'amount_totals': contract_amounts.totals(visible.exclude(state__in=('excluded', 'income'))),
        'page': page, 'state_cards': [(code, label, counts.get(code, 0)) for code, label in HISTORY_STATES], 'total': sum(counts.values()), 'states': HISTORY_STATES,
        'state': request.GET.get('state', ''), 'q': request.GET.get('q', ''), 'reviewer': reviewer, 'batches': batches[:40],
        'candidates': visible.aggregate(n=Sum('copies'))['n'] or 0, 'selected_supplier': names.get(request.GET.get('supplier'))
        or selected_supplier(request.user,request.GET.get('supplier'))})


def act(request):
    action = request.POST.get('action')
    back = request.POST.get('back', '')
    back = back if back.startswith('/suppliers/history/') else reverse('workbench:supplier_history')
    rows = visible_history(request.user)
    if action == 'rebuild':
        if not request.user.is_superuser:
            raise PermissionDenied('仅系统管理员可重新归集')
        counts = history.build(request.user)
        messages.success(request, '已重新归集：%d 份合同资料包 → %d 份合同；自动关联 %d，待确认 %d，冲突 %d，无法识别 %d；新建供应商档案 %d；保留人工处理 %d。'
                         % tuple(counts.get(k, 0) for k in ('candidates', 'contracts', 'auto', 'pending', 'conflict', 'unidentified', 'suppliers_created', 'kept_decided')))
        return redirect(back)
    if action == 'confirm_supplier':
        targets = list(rows.filter(state='auto', supplier_id=request.POST.get('supplier')))
    else:
        targets = selected_rows(request,rows)
    if not targets:
        messages.error(request, '请先勾选要处理的合同')
        return redirect(back)
    done, problems = 0, []
    note = request.POST.get('note', '')
    for row in targets:
        try:
            if action == 'exclude':
                history.exclude(request.user, row, note)
            else:
                history.confirm(request.user, row, note=note or '批量确认：自动关联证据见合同文书', ledger=False)
            done += 1
        except EXPECTED as exc:
            problems.append(f'{row.title[:40]}：{issue(exc)}')
    verb = '排除' if action == 'exclude' else '确认'
    text = f'已{verb} {done} 份合同。' + ('' if action == 'exclude' else '批量确认只确认供应商归属；合同金额须在单份合同页核对编号、金额和签订日期后入台账。')
    messages.success(request, text) if done else None
    for problem in problems[:10]:
        messages.error(request, problem)
    return redirect(back)


@login_required
@require_http_methods(['GET', 'POST'])
def detail(request, pk):
    view_perm(request.user)
    row = get_object_or_404(visible_history(request.user), pk=pk)
    reviewer = can_review(request.user)
    if request.method == 'POST':
        if not reviewer:
            raise PermissionDenied('需要内部业务主数据审核权限')
        try:
            if request.POST.get('action') == 'verify_amount':
                history.verify_amount(request.user, row, amount=request.POST.get('amount', ''), signed_date=request.POST.get('signed_date', ''),
                                      contract_number=request.POST.get('contract_number', ''), note=request.POST.get('note', ''))
                messages.success(request, '已核实：合同作为已核实合同入台账，金额计入正式合计。')
                return redirect('workbench:supplier_history_detail', pk=row.pk)
            if request.POST.get('action') == 'choose_amount':
                from backend.suppliers import contract_amounts
                contract_amounts.choose_value(request.user, row, request.POST.get('amount', ''), request.POST.get('note', ''))
                messages.success(request, '已选定提取金额（仍未核实，不计入正式合计）。')
                return redirect('workbench:supplier_history_detail', pk=row.pk)
            if request.POST.get('action') == 'exclude':
                history.exclude(request.user, row, request.POST.get('note', ''))
                messages.success(request, '已排除，原因已记录。')
            else:
                name = request.POST.get('supplier_other', '').strip() or request.POST.get('supplier_name', '')
                values = {k: request.POST.get(k, '') for k in ('contract_number', 'amount', 'signed_date')}
                _, formal = history.confirm(request.user, row, supplier_name=name, values=values, note=request.POST.get('note', ''))
                messages.success(request, '已确认供应商归属。' + (formal or '编号、金额或签订日期不全，暂只确认归属，金额不计入统计。'))
        except EXPECTED as exc:
            messages.error(request, issue(exc))
        return redirect('workbench:supplier_history_detail', pk=row.pk)
    history.decorate([row])
    if limited(request.user):
        allowed=set(native_sources(request.user).values_list('pk',flat=True))
        row.quote_sources=[source for source in row.quote_sources if source.pk in allowed]
    row.tone = TONES[row.state]
    row.amount_tone = AMOUNT_TONES.get(row.amount_state, 'muted')
    row.ready = row.state == 'confirmed' and row.contract_id is None and row.supplier_id
    log = SupplierChangeLog.objects.filter(object_type='HistoricalContract', object_id=row.pk).select_related('actor').order_by('-created_at')
    return render(request, 'workbench/suppliers_mgmt/history_detail.html', {
        'row': row, 'reviewer': reviewer, 'tones': TONES, 'log': log,
        'amount_evidence_path':row.facts.get('evidence_local') or row.facts.get('evidence_path',''),
        'entered_contract_number':row.code or row.facts.get('contract_number',''), 'files': sorted(row.sources, key=lambda s: (s.get('extension') not in ('.doc', '.docx', '.pdf'), s['path']))})


# --- 合同金额归集 ------------------------------------------------------------------------------------
AMOUNT_TONES = {'verified': 'ok', 'extracted': 'info', 'chosen': 'info', 'multiple': 'danger', 'unclear': 'warn', 'sheet_only': 'warn',
                'missing': 'muted', 'draft': 'warn', '': 'muted'}


def amount_rows(request):
    from backend.suppliers import contract_amounts
    rows = visible_history(request.user).exclude(state__in=('excluded', 'income'))
    supplier = request.GET.get('supplier', '')
    if supplier:
        rows = rows.filter(supplier_id=supplier)
    year = request.GET.get('year', '')
    if year.isdigit():
        rows = rows.filter(amount_year=int(year))
    elif year == 'none':
        rows = rows.filter(amount_year__isnull=True)
    for term in request.GET.get('q', '').split()[:5]:
        rows = rows.filter(Q(title__icontains=term) | Q(code__icontains=term) | Q(folder__icontains=term) | Q(supplier__name__icontains=term))
    return rows, contract_amounts


@login_required
@require_http_methods(['GET', 'POST'])
def amounts(request):
    """提取金额 next to the formal (verified) amounts, the contracts ready for amount verification and the anomaly batches."""
    view_perm(request.user)
    reviewer = can_review(request.user)
    if request.method == 'POST':
        if not reviewer:
            raise PermissionDenied('需要内部业务主数据审核权限')
        return amount_act(request)
    rows, contract_amounts = amount_rows(request)
    totals = contract_amounts.totals(rows)
    tab = request.GET.get('tab') if request.GET.get('tab') in ('verify', 'anomaly', 'verified') else 'verify'
    group = request.GET.get('group', '')
    if tab == 'verify':
        listed = rows.filter(amount_state__in=contract_amounts.EXTRACTED).order_by(F('amount_year').desc(nulls_last=True), F('supplier__name').asc(nulls_last=True), '-code')
    elif tab == 'verified':
        listed = rows.filter(amount_state='verified').order_by('-amount_year', 'supplier__name')
    else:
        listed = rows.filter(amount_state__in=contract_amounts.ANOMALIES).order_by('amount_state', '-amount_year', 'folder')
        if group:
            listed = [r for r in listed if contract_amounts.reason_group(r.amount_state, r.amount_reason) == group]
    page = Paginator(listed, 50).get_page(request.GET.get('page'))
    for row in page.object_list:
        row.tone = TONES[row.state]
        row.amount_tone = AMOUNT_TONES.get(row.amount_state, 'muted')
        row.ready = row.state == 'confirmed' and row.contract_id is None and row.supplier_id
    groups = sorted(totals['by_reason'].items(), key=lambda kv: -kv[1])
    years = sorted({y for y in visible_history(request.user).values_list('amount_year', flat=True) if y}, reverse=True)
    return render(request, 'workbench/suppliers_mgmt/history_amounts.html', {
        'totals': totals, 'tab': tab, 'group': group, 'groups': groups, 'page': page, 'reviewer': reviewer, 'years': years,
        'year': request.GET.get('year', ''), 'q': request.GET.get('q', ''),
        'selected_supplier': selected_supplier(request.user,request.GET.get('supplier')),
        'pending_attribution': rows.filter(amount_state__in=contract_amounts.EXTRACTED).exclude(state='confirmed').count()})


def amount_act(request):
    from backend.suppliers import contract_amounts
    back = request.POST.get('back', '')
    back = back if back.startswith('/suppliers/history/') else reverse('workbench:supplier_history_amounts')
    rows = visible_history(request.user)
    action = request.POST.get('action')
    if action == 'choose':
        row = get_object_or_404(rows, pk=request.POST.get('row'))
        try:
            contract_amounts.choose_value(request.user, row, request.POST.get('amount', ''), request.POST.get('note', ''))
            messages.success(request, f'已为“{row.title[:30]}”选定提取金额 {row.extracted_amount} 元（仍未核实，不计入正式合计）。')
        except EXPECTED as exc:
            messages.error(request, issue(exc))
        return redirect(back)
    if action == 'rebuild':
        if not request.user.is_superuser:
            raise PermissionDenied('仅系统管理员可重新提取')
        counts = contract_amounts.build(request.user)
        messages.success(request, '已重新提取合同金额：' + '，'.join(f'{dict(AMOUNT_LABELS).get(k, k)} {v}' for k, v in sorted(counts.items())))
        return redirect(back)
    # Batch verification: only the ticked rows with a signing date typed from the original.
    done, problems, skipped = 0, [], 0
    for row in selected_rows(request,rows):
        # The bulk workflow accepts only an already extracted/explicitly chosen
        # total. Missing, conflicting or spreadsheet-only amounts need a
        # contract-by-contract review against the original before ledger entry.
        if row.amount_state not in contract_amounts.EXTRACTED or row.extracted_amount is None:
            problems.append(f'“{row.title[:40]}”：金额仍属异常或缺失，请到单份合同页核对原件，不能批量核实。')
            continue
        signed = request.POST.get(f'signed_{row.pk}', '').strip()
        if not signed:
            skipped += 1
            continue
        entered_amount = request.POST.get(f'amount_{row.pk}', '').strip()
        if history.amount_of(entered_amount) != row.extracted_amount:
            problems.append(f'“{row.title[:40]}”：填报金额与提取金额不一致，请到单份合同页核对原件。')
            continue
        try:
            history.verify_amount(request.user, row, amount=entered_amount, signed_date=signed,
                                  contract_number=request.POST.get(f'number_{row.pk}', ''), note=request.POST.get('note', ''))
            done += 1
        except EXPECTED as exc:
            problems.append(issue(exc))
    if done:
        messages.success(request, f'已核实 {done} 份合同，作为已核实合同入台账，金额计入正式合计。')
    if skipped:
        messages.error(request, f'{skipped} 份勾选的合同没有填写签订日期，未核实。')
    if not done and not skipped and not problems:
        messages.error(request, '请先勾选要核实的合同')
    for problem in problems[:10]:
        messages.error(request, problem)
    return redirect(back)

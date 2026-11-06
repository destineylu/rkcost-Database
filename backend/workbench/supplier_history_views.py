"""供应商管理 → 历史合同归集: de-duplicated historical contracts, their supplier attribution and batch confirmation."""
from collections import Counter

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from backend.suppliers import history
from backend.suppliers.models import HISTORY_STATES, Supplier, SupplierChangeLog
from backend.suppliers.services import supplier_scope

from .supplier_mgmt_views import EXPECTED, issue, view_perm

TONES = {'auto': 'info', 'pending': 'warn', 'conflict': 'danger', 'unidentified': 'muted', 'income': 'muted', 'confirmed': 'ok', 'excluded': 'muted'}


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
    visible = history.visible(request.user)
    counts = Counter(visible.values_list('state', flat=True))
    rows = filtered(request, visible).order_by('state', '-code', 'folder')
    # The suppliers with automatically attributed contracts, for confirming one supplier's contracts at once.
    by_supplier = Counter(visible.filter(state='auto').values_list('supplier_id', flat=True))
    names = {s.pk: s for s in Supplier.objects.filter(pk__in=by_supplier)}
    batches = sorted(((names[k], n) for k, n in by_supplier.items() if k in names), key=lambda x: (-x[1], x[0].name))
    page = Paginator(rows, 50).get_page(request.GET.get('page'))
    for row in history.decorate(list(page.object_list)):
        row.tone = TONES[row.state]
    return render(request, 'workbench/suppliers_mgmt/history.html', {
        'page': page, 'state_cards': [(code, label, counts.get(code, 0)) for code, label in HISTORY_STATES], 'total': sum(counts.values()), 'states': HISTORY_STATES,
        'state': request.GET.get('state', ''), 'q': request.GET.get('q', ''), 'reviewer': reviewer, 'batches': batches[:40],
        'candidates': visible.aggregate(n=Sum('copies'))['n'] or 0, 'selected_supplier': names.get(request.GET.get('supplier'))
        or Supplier.objects.filter(pk=request.GET.get('supplier') or None).first()})


def act(request):
    action = request.POST.get('action')
    back = request.POST.get('back', '')
    back = back if back.startswith('/suppliers/history/') else reverse('workbench:supplier_history')
    rows = history.visible(request.user)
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
        targets = list(rows.filter(pk__in=request.POST.getlist('ids')))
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
    row = get_object_or_404(history.visible(request.user), pk=pk)
    reviewer = can_review(request.user)
    if request.method == 'POST':
        if not reviewer:
            raise PermissionDenied('需要内部业务主数据审核权限')
        try:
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
    row.tone = TONES[row.state]
    log = SupplierChangeLog.objects.filter(object_type='HistoricalContract', object_id=row.pk).select_related('actor').order_by('-created_at')
    return render(request, 'workbench/suppliers_mgmt/history_detail.html', {
        'row': row, 'reviewer': reviewer, 'tones': TONES, 'log': log, 'files': sorted(row.sources, key=lambda s: (s.get('extension') not in ('.doc', '.docx', '.pdf'), s['path']))})

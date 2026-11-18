"""Supplier items for the unified 待处理 page; each links to where it is handled."""
from datetime import date, timedelta

from django.urls import reverse

from . import lifecycle, policy
from .models import ContractPerformance, Rectification, SupplierApproval, SupplierLicense, SupplierQualification


def supplier_todos(user, today=None, limit=60):
    today = today or date.today()
    if not user.has_perm('suppliers.view_supplier'):
        return []
    from backend.workbench.pending_scope import supplier_objects
    items = []
    for approval in supplier_objects(SupplierApproval,user).filter(state='pending').select_related('supplier')[:200]:
        if lifecycle.can_act(user, approval):
            stage = lifecycle.waiting_for(approval)
            items.append({'kind': '审批', 'title': approval.title, 'what': '待复核登记' if stage == 'review' else f"待{approval.steps[stage]['label']}",
                          'url': reverse('workbench:supplier_approval', args=[approval.pk]), 'urgent': True})
    manager = user.has_perm('suppliers.manage_supplier_records')
    if manager:
        for license in supplier_objects(SupplierLicense,user).select_related('supplier').filter(expires_on__isnull=False, expires_on__lte=today + timedelta(days=90)):
            reminder = policy.license_reminder(license, today)
            if reminder:
                items.append({'kind': '证照', 'title': f'{license.supplier.name}：{license.license_type}', 'what': f"{reminder['stage']}（{license.expires_on}）· {reminder['action']}",
                              'url': reverse('workbench:supplier_record', args=[license.supplier_id]) + '#licenses', 'urgent': reminder['level'] != 'notice'})
        for q in supplier_objects(SupplierQualification,user).select_related('supplier', 'category').filter(documents_due__isnull=False, status__in=('pending_fix', 'trial')):
            if q.documents_due <= today + timedelta(days=7):
                items.append({'kind': '补正', 'title': f'{q.supplier.name}：{q.category}', 'what': f'资料补齐期限 {q.documents_due}' + ('（已逾期，不得扩大使用）' if q.documents_due < today else ''),
                              'url': reverse('workbench:supplier_record', args=[q.supplier_id]), 'urgent': q.documents_due < today})
        for q in supplier_objects(SupplierQualification,user).select_related('supplier', 'category').filter(exception_until__isnull=False, exception_until__lt=today, status='trial'):
            items.append({'kind': '例外准入', 'title': f'{q.supplier.name}：{q.category}', 'what': f'例外准入已于 {q.exception_until} 到期，不得继续使用', 'url': reverse('workbench:supplier_record', args=[q.supplier_id]), 'urgent': True})
    for rect in supplier_objects(Rectification,user).select_related('supplier').filter(closed_at__isnull=True):
        if rect.reviewer_id == user.pk or manager:
            overdue = rect.deadline < today
            items.append({'kind': '整改', 'title': f'{rect.supplier.name}：{rect.facts[:30]}', 'what': ('已逾期，须升级管理措施' if overdue else f'整改期限 {rect.deadline}') + ('，由你复核' if rect.reviewer_id == user.pk else ''),
                          'url': reverse('workbench:supplier_record', args=[rect.supplier_id]) + '#rectifications', 'urgent': overdue})
    if user.has_perm('suppliers.evaluate_supplier') or manager:
        for perf in supplier_objects(ContractPerformance,user).select_related('contract__supplier').filter(evaluation_due__isnull=False, evaluation_due__lte=today):
            if not perf.contract.evaluations.filter(state='confirmed').exists():
                items.append({'kind': '评价', 'title': f'{perf.contract.supplier.name}：{perf.contract.contract_number}', 'what': f'评价触发日 {perf.evaluation_due}，尚无已确认评价',
                              'url': reverse('workbench:supplier_evaluation_new') + f'?contract={perf.contract_id}', 'urgent': False})
    if manager:
        seen = set()
        for q in supplier_objects(SupplierQualification,user).select_related('supplier').filter(status__in=('trial', 'effective')):
            if q.supplier_id in seen:
                continue
            seen.add(q.supplier_id)
            warning = policy.cooperation_warning(q.supplier, since=q.trial_since or q.created_at.date(), today=today)
            if warning:
                items.append({'kind': '未合作', 'title': q.supplier.name, 'what': warning['text'], 'url': reverse('workbench:supplier_record', args=[q.supplier_id]),
                              'urgent': warning['level'] == 'dormant'})
    items.sort(key=lambda i: (not i['urgent'], i['kind']))
    return items[:limit]

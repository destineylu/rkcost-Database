"""Data for the work-focused home page and the framework "next step" hint.

Everything here reads existing business queries; nothing is stored or configured. Records that the system itself flagged as
simulated (work orders / settlements: simulated_business, contracts / publications: simulation_only) are left out by default.
Records without such a flag are never judged by name.
"""
from backend.core.models import (CostAnalysisReport, NativeExcelPartialPriceEvidence, NativeExcelPriceCandidate,
                                 PricePublication, ContractPriceSubmission)
from backend.settlement import services as settlement
from backend.suppliers.models import BusinessMasterCandidate, BusinessMasterDecision


def is_simulated_work(work):
    return bool((work.source_snapshot or {}).get('simulated_business'))


def is_simulated_draft(draft):
    return bool((draft.snapshot or {}).get('simulated_business'))


def is_simulated_contract(contract):
    return bool((contract.snapshot or {}).get('simulation_only'))


def recent_quotes(user, limit=5):
    from backend.quotation.models import QuoteDraft
    from backend.quotation.services import summary
    rows = []
    for quote in QuoteDraft.objects.filter(owner=user).order_by('-updated_at')[:limit]:
        try:
            result = summary(quote)
            rows.append({'quote': quote, 'total': result['total'], 'pending': result['pending'], 'lines': len(result['rows'])})
        except Exception:
            rows.append({'quote': quote, 'total': None, 'pending': 0, 'lines': 0})
    return rows


def recent_reports(user, limit=5):
    return list(CostAnalysisReport.objects.filter(owner=user).order_by('-created_at')[:limit])


def my_todos(user, include_simulated=False, limit=6):
    """Work this account can act on now: price batches, quantity checks, settlement review / approval."""
    from .business_views import contract_queryset, work_queryset
    todos = []
    if not user.has_perm('core.view_business_settlement'):
        return todos
    contracts = contract_queryset(user)
    if user.has_perm('core.add_reviewdecision') or user.has_perm('core.publish_price'):
        from .review_queue import batch_queue
        try:
            for row in batch_queue(user, contracts, ''):
                if not include_simulated and is_simulated_contract(row['batch'].contract):
                    continue
                todos.append({'title': row['batch'].contract.name, 'what': row['state'], 'action': row['action'], 'url_name': 'workbench:business_price_batch',
                              'arg': row['batch'].pk, 'when': row['batch'].created_at})
        except Exception:
            pass
    for work in work_queryset(user).order_by('-created_at')[:100]:
        if not include_simulated and is_simulated_work(work):
            continue
        state = settlement.state('work_order', work.pk)
        has_extra = bool((work.source_snapshot or {}).get('supplementary'))
        if state == 'submitted' and has_extra and user.has_perm('core.confirm_framework_terms') and work.owner_id != user.pk:
            todos.append({'title': f'工单 {work.key}', 'what': '含协议外补充行，待额外审核', 'action': '去额外审核', 'url_name': 'workbench:business_work', 'arg': work.pk, 'when': work.created_at})
        elif state == ('supplement_approved' if has_extra else 'submitted') and user.has_perm('core.review_work_quantity') and work.owner_id != user.pk:
            todos.append({'title': f'工单 {work.key}', 'what': '待独立核定工程量', 'action': '去核量', 'url_name': 'workbench:business_work', 'arg': work.pk, 'when': work.created_at})
        elif state == 'quantity_accepted' and work.owner_id == user.pk:
            todos.append({'title': f'工单 {work.key}', 'what': '工程量已核定，待生成结算计算', 'action': '去计算', 'url_name': 'workbench:business_work', 'arg': work.pk, 'when': work.created_at})
        elif state == 'draft' and work.owner_id == user.pk:
            todos.append({'title': f'工单 {work.key}', 'what': '草稿，待提交核量', 'action': '继续填报', 'url_name': 'workbench:business_work', 'arg': work.pk, 'when': work.created_at})
    for draft in settlement.authorized_drafts(user).select_related('work_order').order_by('-created_at')[:100]:
        if not include_simulated and is_simulated_draft(draft):
            continue
        state = settlement.state('settlement', draft.pk)
        owner_id = draft.work_order.owner_id
        if state == 'calculated' and user.has_perm('core.review_settlement') and owner_id != user.pk:
            todos.append({'title': f'结算 {draft.work_order.key}', 'what': '待独立复核', 'action': '去复核', 'url_name': 'workbench:business_settlement', 'arg': draft.pk, 'when': draft.created_at})
        elif state == 'reviewed' and user.has_perm('core.approve_settlement') and owner_id != user.pk:
            todos.append({'title': f'结算 {draft.work_order.key}', 'what': '已复核，待批准冻结', 'action': '去批准', 'url_name': 'workbench:business_settlement', 'arg': draft.pk, 'when': draft.created_at})
    todos.sort(key=lambda t: t['when'], reverse=True)
    return todos[:limit]


def is_reviewer(user):
    return any(user.has_perm(p) for p in ('core.add_reviewdecision', 'core.publish_price', 'core.review_work_quantity',
                                          'core.review_settlement', 'core.approve_settlement'))


def data_status():
    """One-line figures from live queries; candidates are never counted as approved prices."""
    published = PricePublication.objects.all()
    simulated_published = sum(1 for p in published if (p.approved_scope or {}).get('simulation_only'))
    decided = BusinessMasterDecision.objects.filter(outcome='confirmed').values('candidate_id')
    return {
        'history_rows': NativeExcelPriceCandidate.objects.count() + NativeExcelPartialPriceEvidence.objects.count(),
        'published': published.count() - simulated_published,
        'pending_packages': BusinessMasterCandidate.objects.filter(kind='contract').exclude(pk__in=decided).count(),
        'simulated_published': simulated_published,
    }


def simulated_counts(user):
    """Number of records the system itself flagged as simulated and visible to this account."""
    from .business_views import contract_queryset, work_queryset
    if not user.has_perm('core.view_business_settlement'):
        return {'works': 0, 'drafts': 0, 'contracts': 0, 'total': 0}
    works = sum(1 for w in work_queryset(user)[:300] if is_simulated_work(w))
    drafts = sum(1 for d in settlement.authorized_drafts(user)[:300] if is_simulated_draft(d))
    contracts = sum(1 for c in contract_queryset(user)[:300] if is_simulated_contract(c))
    return {'works': works, 'drafts': drafts, 'contracts': contracts, 'total': works + drafts + contracts}


def contract_price_status(contract):
    """What has actually happened to this agreement's prices (agreement confirmed is not price approved)."""
    batches = list(ContractPriceSubmission.objects.filter(contract=contract))
    if not batches:
        return ('未提交价格', 'amber', '协议身份已确认，价格清单尚未提交审核')
    ids = [i for b in batches for i in b.payload.get('price_revision_ids', [])]
    published = PricePublication.objects.filter(price_id__in=ids).count() if ids else 0
    if ids and published == len(ids):
        return (f'单价已发布 {published} 条', 'ok', '价格已双审并由第三人发布')
    return ('单价待双审发布', 'amber', f'已提交 {len(ids)} 条，已发布 {published} 条')


def framework_next_step(user, contracts, works, drafts):
    """The single most useful next step given what is missing, limited to pages this account may use."""
    if not contracts:
        if user.has_perm('suppliers.review_business_master'):
            return {'text': '协议身份尚未确认：先在“合同主数据确权”核对合同、供应商和适用口径。', 'url_name': 'workbench:business_master_index', 'button': '去主数据确权'}
        return {'text': '协议身份尚未确认：需有主数据确权权限的人员处理，当前账号无此权限。', 'url_name': None, 'button': ''}
    statuses = [contract_price_status(c)[1] for c in contracts]
    if 'ok' not in statuses:
        if user.has_perm('core.add_reviewdecision') or user.has_perm('core.publish_price'):
            return {'text': '协议已确权，但协议单价尚未发布：需要两名审核人独立审核、第三人发布后才能用于结算。', 'url_name': 'workbench:integration_reviews', 'button': '去审核中心'}
        if user.has_perm('core.add_pricedraftrevision'):
            return {'text': '协议已确权，但协议单价尚未发布：先在协议页提交价格清单，等待双人审核。', 'url_name': 'workbench:business_contract', 'arg': contracts[0].pk, 'button': '打开协议'}
        return {'text': '协议已确权，但协议单价尚未发布：需审核人员处理，当前账号无审核权限。', 'url_name': None, 'button': ''}
    if not works:
        if user.has_perm('core.submit_work_order'):
            ready = next(c for c in contracts if contract_price_status(c)[1] == 'ok')
            return {'text': '协议单价已发布，尚无工单：填写维修提报（无需 Excel）或上传完工量，创建第一张工单。', 'url_name': 'workbench:business_repair_new', 'arg': ready.pk, 'button': '维修提报'}
        return {'text': '协议单价已发布，尚无工单：需有填报权限的人员创建，当前账号无此权限。', 'url_name': None, 'button': ''}
    if not drafts:
        return {'text': '已有工单，尚无结算：工程量经独立核定后可生成结算计算。', 'url_name': 'workbench:business_work', 'arg': works[0].pk, 'button': '打开最近工单'}
    return None

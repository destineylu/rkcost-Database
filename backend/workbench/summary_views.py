"""Read-only statistics of framework settlement per agreement. Records flagged as simulated are left out unless asked for."""
from collections import Counter, defaultdict
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.views.decorators.http import require_GET

from backend.settlement import services as settlement
from . import home_data as data


def _money(value):
    return Decimal(str(value or '0'))


def _blank():
    return {'works': 0, 'pending': 0, 'in_review': 0, 'in_review_total': Decimal(0), 'approved': 0, 'approved_total': Decimal(0),
            'extra_lines': 0, 'extra_total': Decimal(0)}


@login_required
@require_GET
def by_agreement(request):
    user = request.user
    if not user.has_perm('core.view_business_settlement'):
        raise PermissionDenied
    from .business_views import contract_queryset, work_queryset
    show_sim = request.GET.get('sim') == '1'
    contracts = [c for c in contract_queryset(user).filter(cluster__kind='framework').order_by('business_number', '-version')
                 if show_sim or not data.is_simulated_contract(c)]
    works = [w for w in work_queryset(user).order_by('-work_date')[:500] if show_sim or not data.is_simulated_work(w)]
    drafts = [d for d in settlement.authorized_drafts(user).select_related('work_order').order_by('-created_at')[:500]
              if show_sim or not data.is_simulated_draft(d)]
    latest = {}
    for d in drafts:
        latest.setdefault(d.work_order_id, d)  # newest revision per work order
    rows = []
    by_contract = defaultdict(_blank)
    for work in works:
        item = by_contract[work.agreement_id]
        item['works'] += 1
        draft = latest.get(work.pk)
        status = settlement.state('settlement', draft.pk) if draft else None
        work_state = settlement.state('work_order', work.pk)
        total = _money(draft.snapshot.get('total')) if draft else None
        if draft and status == 'approved':
            item['approved'] += 1
            item['approved_total'] += total
        elif draft and status in ('calculated', 'reviewed'):
            item['in_review'] += 1
            item['in_review_total'] += total
        elif work_state not in ('returned', 'withdrawn'):
            item['pending'] += 1
        extra = (work.source_snapshot or {}).get('supplementary', [])
        item['extra_lines'] += len(extra)
        item['extra_total'] += sum((_money(x['quantity']) * _money(x['unit_price']) for x in extra), Decimal(0))
        rows.append({'work': work, 'repair': (work.source_snapshot or {}).get('repair') or {}, 'draft': draft, 'status': status or work_state, 'total': total})
    table = [{'contract': c, 'price_status': data.contract_price_status(c), **by_contract.get(c.pk, _blank())} for c in contracts]
    by_month = Counter(w.work_date.strftime('%Y-%m') for w in works if w.work_date)
    by_reporter = Counter(((w.source_snapshot or {}).get('repair') or {}).get('reporter') or w.owner.get_username() for w in works)
    totals = {'works': len(works), 'approved_total': sum((t['approved_total'] for t in table), Decimal(0)),
              'in_review_total': sum((t['in_review_total'] for t in table), Decimal(0)), 'extra_lines': sum(t['extra_lines'] for t in table)}
    return render(request, 'workbench/business/framework_summary.html', {
        'table': table, 'rows': rows[:30], 'by_month': sorted(by_month.items()), 'by_reporter': by_reporter.most_common(10), 'totals': totals,
        'show_sim': show_sim, 'nav': 'framework'})

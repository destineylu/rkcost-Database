"""List of records the system itself flagged as simulated, kept apart from real business views."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.views.decorators.http import require_GET

from backend.core.models import PricePublication
from backend.settlement import services as settlement
from . import home_data as data


@login_required
@require_GET
def records(request):
    user = request.user
    if not user.has_perm('core.view_business_settlement'):
        raise PermissionDenied
    from .business_views import contract_queryset, work_queryset
    works = [w for w in work_queryset(user).order_by('-created_at')[:300] if data.is_simulated_work(w)]
    drafts = [d for d in settlement.authorized_drafts(user).select_related('work_order').order_by('-created_at')[:300] if data.is_simulated_draft(d)]
    contracts = [c for c in contract_queryset(user)[:300] if data.is_simulated_contract(c)]
    publications = [p for p in PricePublication.objects.select_related('price')[:300] if (p.approved_scope or {}).get('simulation_only')]
    return render(request, 'workbench/simulation_records.html', {
        'works': works, 'drafts': drafts, 'contracts': contracts, 'publications': publications, 'nav': 'framework',
        'total': len(works) + len(drafts) + len(contracts) + len(publications)})

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET
from . import framework_agreements


def _authorize(user):
    if not user.has_perm('core.view_business_settlement'):
        raise PermissionDenied('需要正式结算查询权限')


@login_required
@require_GET
def index(request):
    _authorize(request.user)
    agreements = framework_agreements.scan()
    q = request.GET.get('q', '').strip()[:80]
    if q:
        agreements = [a for a in agreements if q.casefold() in a['name'].casefold()
                      or any(q.casefold() in f['name'].casefold() for f in a['files'])]
    totals = {'agreements': len(agreements), 'with_price': sum(1 for a in agreements if a['price_files']),
              'ingested': sum(1 for a in agreements if a['ingested_price_files']),
              'rows': sum(a['ingested_rows'] for a in agreements)}
    return render(request, 'workbench/business/framework_agreements.html', {
        'agreements': agreements, 'totals': totals, 'q': q, 'root': framework_agreements.root(),
        'available': framework_agreements.root().is_dir(), 'nav': 'framework'})


@login_required
@require_GET
def detail(request, key):
    _authorize(request.user)
    agreement = framework_agreements.find(key)
    if agreement is None:
        raise Http404
    listed = [f['relative'] for f in agreement['price_files']]
    selected = request.GET.get('file') or (listed[0] if listed else '')
    if selected not in listed:
        selected = ''
    sheets = framework_agreements.preview(agreement, selected) if selected else None
    return render(request, 'workbench/business/framework_agreement_detail.html', {
        'agreement': agreement, 'selected': selected, 'sheets': sheets, 'nav': 'framework'})

"""供应商智能驾驶舱 pages and JSON: the 供应商总览 tab, its data, the supplier profile, Q&A and location review.

Every endpoint reads through backend.suppliers.cockpit.Scope, so supplier-limited accounts and document permissions
apply to the map, the metrics, the graph, the profile and the answers alike.
"""
import json
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from backend.suppliers import cockpit, geo, insight
from backend.suppliers.models import LocationEvidence, Supplier
from backend.suppliers.services import scoped_suppliers

STATIC = Path(__file__).parent / 'static' / 'workbench'
GEO_LAYERS = ('china', 'beijing')


def view_perm(user):
    if not user.has_perm('suppliers.view_supplier'):
        raise PermissionDenied('没有供应商管理访问权限')


def private_json(payload, status=200):
    response = JsonResponse(payload, status=status, json_dumps_params={'ensure_ascii': False})
    response['Cache-Control'] = 'private, no-store'
    return response


def asset_version():
    """Changes whenever the cockpit script, the chart library or a map boundary file changes, so cached copies are never stale."""
    files = [STATIC / 'supplier-cockpit.js', STATIC / 'vendor' / 'echarts-5.6.0.min.js', Path(geo.__file__)]
    return '%x' % int(max([f.stat().st_mtime for f in files] + [geo.boundary_version()]))


@require_GET
@login_required
def page(request):
    view_perm(request.user)
    from backend.workbench.supplier_mgmt_views import overview_summary
    from backend.workbench import document_access as access
    limited = access.enabled() and not access.is_admin(request.user)
    context = {'nav': 'supplier_dashboard', 'can_decide': geo.can_decide(request.user) and not limited, 'limited': limited,
               'map_source': geo.map_source(), 'asset_version': asset_version()}
    if not limited:
        context.update(overview_summary(request.user))
    else:
        # Scoped accounts keep the server-rendered list of the ledger contracts they are fully authorized for.
        from backend.suppliers.services import effective_contracts
        from backend.workbench.document_business import allowed_contracts
        ids = set(allowed_contracts(request.user).exclude(supplier_contract__isnull=True).values_list('supplier_contract_id', flat=True))
        context['scoped_ledger'] = [r for r in effective_contracts() if r['contract'].pk in ids]
    return render(request, 'suppliers/cockpit.html', context)


@require_GET
@login_required
def data(request):
    view_perm(request.user)
    return private_json(cockpit.build(request.user, request.GET))


@require_GET
@login_required
def profile(request, supplier_id):
    view_perm(request.user)
    result = cockpit.profile(request.user, supplier_id)
    if result is None:
        return private_json({'error': '没有该供应商的可见合同'}, status=404)
    return private_json(result)


@require_POST
@login_required
def ask(request):
    view_perm(request.user)
    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        body = {}
    question = str(body.get('question') or request.POST.get('question') or '').strip()[:300]
    if not question:
        return private_json({'error': '请输入问题'}, status=400)
    return private_json(insight.answer(request.user, question))


@login_required
@require_http_methods(['GET', 'POST'])
def locations(request):
    """地域信息补充: review the candidates read from the originals, resolve conflicts, add a place with its basis."""
    view_perm(request.user)
    scope = cockpit.Scope(request.user)
    if scope.limited:
        raise PermissionDenied('地域信息维护需要完整资料权限')
    decider = geo.can_decide(request.user)
    if request.method == 'POST':
        if not decider:
            raise PermissionDenied('需要供应商管理员或主数据确认权限')
        action = request.POST.get('action', '')
        try:
            if action in ('confirmed', 'rejected'):
                row = get_object_or_404(LocationEvidence, pk=request.POST.get('id'))
                geo.decide(request.user, row, action, request.POST.get('note', ''))
                messages.success(request, '已' + ('确认' if action == 'confirmed' else '驳回') + '：' + row.value[:40])
            elif action == 'batch':
                if request.POST.get('checked_originals') != '1':
                    raise ValidationError('批量确认前须勾选“我已核对原件”')
                ids = request.POST.getlist('ids')[:200]
                done = 0
                for row in LocationEvidence.objects.filter(pk__in=ids, state='candidate'):
                    geo.decide(request.user, row, 'confirmed', '批量确认：已核对原件')
                    done += 1
                messages.success(request, f'已确认 {done} 条地域信息')
            elif action == 'manual':
                supplier = get_object_or_404(scoped_suppliers(request.user), pk=request.POST.get('supplier'))
                geo.add_manual(request.user, supplier, request.POST.get('address', ''), request.POST.get('basis', ''))
                messages.success(request, '已登记：' + supplier.name)
            elif action == 'scan':
                counts = geo.scan(request.user)
                messages.success(request, '已重新读取合同原件：新增供应商地址 %d 条、工程地点 %d 条（已处理的记录不变）'
                                 % (counts.get('created_supplier', 0), counts.get('created_site', 0)))
            else:
                raise ValidationError('未知操作')
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, '；'.join(exc.messages) if isinstance(exc, ValidationError) else str(exc))
        target = request.POST.get('back', '')
        return redirect(target if target.startswith('/suppliers/') else 'workbench:supplier_cockpit_locations')
    state = request.GET.get('state', 'candidate')
    subject = 'site' if request.GET.get('subject') == 'site' else 'supplier'
    q = request.GET.get('q', '').strip()[:60]
    rows = LocationEvidence.objects.filter(subject=subject).select_related('supplier', 'historical', 'decided_by')
    if state in ('candidate', 'confirmed', 'rejected'):
        rows = rows.filter(state=state)
    if q:
        rows = rows.filter(supplier__name__icontains=q) if subject == 'supplier' else rows.filter(historical__title__icontains=q)
    conflicts = cockpit.location_conflicts(list(rows.values_list('supplier_id', flat=True).distinct())) if subject == 'supplier' else set()
    ordered = sorted(rows, key=lambda r: (r.supplier_id not in conflicts, r.supplier.name if r.supplier else '', r.source))
    for r in ordered:
        r.conflict = r.supplier_id in conflicts
        r.file = str(r.evidence.get('path', '')).replace('\\', '/').rsplit('/', 1)[-1]
        r.snippet = r.evidence.get('snippet') or r.evidence.get('basis') or ''
        r.locator = r.evidence.get('locator', '')
    counts = {s: LocationEvidence.objects.filter(subject=subject, state=s).count() for s in ('candidate', 'confirmed', 'rejected')}
    located = {r['supplier_id'] for r in LocationEvidence.objects.filter(subject='supplier').exclude(state='rejected').values('supplier_id')}
    unlocated = [s for s in scoped_suppliers(request.user).order_by('name') if s.pk not in located and not geo.valid_uscc(s.unified_credit_code)]
    return render(request, 'suppliers/cockpit_locations.html', {
        'nav': 'supplier_dashboard', 'page': Paginator(ordered, 60).get_page(request.GET.get('page')), 'state': state, 'subject': subject, 'q': q,
        'counts': counts, 'decider': decider, 'conflict_count': len(conflicts), 'unlocated': unlocated[:200],
        'suppliers': scoped_suppliers(request.user).order_by('name')})


# --- Local assets (CSP: script-src 'self') ----------------------------------------------------------
def _file(path, content_type):
    response = FileResponse(path.open('rb'), content_type=content_type)
    response['Cache-Control'] = 'private, max-age=3600'
    return response


@require_GET
@login_required
def script(request):
    view_perm(request.user)
    return _file(STATIC / 'supplier-cockpit.js', 'text/javascript; charset=utf-8')


@require_GET
@login_required
@gzip_page
def echarts(request):
    view_perm(request.user)
    return _file(STATIC / 'vendor' / 'echarts-5.6.0.min.js', 'text/javascript; charset=utf-8')


@require_GET
@login_required
@gzip_page
def geojson(request, name):
    view_perm(request.user)
    if name not in GEO_LAYERS:
        raise Http404()
    body = geo.boundary(name)
    if body is None:
        # Never substitute another source: the page shows the reason instead of a map.
        return private_json({'error': '地图边界数据未通过校验：' + geo.layer_source(name)['note']}, status=503)
    response = HttpResponse(body, content_type='application/json; charset=utf-8')
    response['Cache-Control'] = 'private, max-age=3600'
    return response

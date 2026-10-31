import hashlib
import json
from functools import wraps
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.http import Http404
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods
from backend.settlement.work_order_packets_hypothesis import build_work_order_revision_hypothesis
from backend.settlement.settlement_preview_hypothesis import build_settlement_preview_hypothesis
from .services import framework_candidate, match, records, stats

_PACKETS = {}

def registry_login_required(view):
    @wraps(view)
    def wrapped(request,*args,**kwargs):
        if settings.WORKBENCH_MODE=='registry' and not request.user.is_authenticated:
            return login_required(view)(request,*args,**kwargs)
        return view(request,*args,**kwargs)
    return wrapped


@require_GET
@registry_login_required
def home(request):
    rows = records()
    return render(request, 'demo/home.html', {'stats': stats(rows), 'nav': 'demo'})

@require_GET
@registry_login_required
def indicators(request):
    rows = records() + [framework_candidate()]
    source = request.GET.get('source', '')
    query = request.GET.get('q', '').strip().casefold()
    if source: rows = [r for r in rows if r['source_type'] == source]
    if query: rows = [r for r in rows if query in json_text(r).casefold()]
    return render(request, 'demo/indicators.html', {'rows': rows[:100], 'stats': stats(records()), 'nav': 'indicators'})

def json_text(row):
    return ' '.join(str(value or '') for value in row.values())

@require_http_methods(['GET', 'POST'])
@registry_login_required
def reference(request):
    result = match(request.POST.get('prompt', '电气配管约20m')) if request.method == 'POST' else None
    return render(request, 'demo/reference.html', {'result': result, 'nav': 'reference'})

@require_GET
@registry_login_required
def reference_report(request):
    result = match(request.GET.get('q', '电气配管约20m'))
    return render(request, 'demo/report.html', {'result': result, 'nav': 'reference'})

@require_GET
@registry_login_required
def framework(request):
    return render(request, 'demo/framework.html', {'agreement': framework_candidate(), 'nav': 'framework','saved':request.session.get('framework_previews',{}) if settings.WORKBENCH_MODE=='registry' else {}})

@require_http_methods(['GET', 'POST'])
@registry_login_required
def work_order(request):
    if request.method == 'GET': return render(request, 'demo/work_order.html', {'nav': 'framework'})
    try:
        packet = build_work_order_revision_hypothesis('DEMO-WO-001', 1, 'demo-group', 'RK-F-GC-2026-086',
            request.POST.get('work_date', '2026-10-01'), [{'position': 1, 'price_code': request.POST.get('price_code', '1.1'),
            'quantity_raw': request.POST.get('quantity_raw', '2.5'), 'unit_raw': request.POST.get('unit_raw', 'm²'),
            'measurement_evidence_ref': {'source': 'demo-input'}}])
        key = hashlib.sha256(packet['snapshot_sha256'].encode()).hexdigest()
        if settings.WORKBENCH_MODE=='registry':
            packets=request.session.get('framework_previews',{})
            packets[key]=json.loads(json.dumps(packet,default=str))
            request.session['framework_previews']=dict(list(packets.items())[-20:])
        else:_PACKETS[key] = packet
        return redirect('/demo/framework/preview/?key=' + key)
    except Exception as exc:
        return render(request, 'demo/work_order.html', {'nav': 'framework', 'error': str(exc)}, status=400)

@require_GET
@registry_login_required
def preview(request):
    packet = (request.session.get('framework_previews',{}) if settings.WORKBENCH_MODE=='registry' else _PACKETS).get(request.GET.get('key'))
    if packet is None: raise Http404
    result=build_settlement_preview_hypothesis(packet)
    if request.GET.get('export')=='xlsx':
        from backend.workbench.unified_price_views import workbook_bytes
        rows=[[r['position'],r['price_code'],r['quantity_raw'],r['unit_raw'],str(r['unit_price_raw']),str(r['line_amount']),'HYPOTHESIS ONLY - DO NOT USE FOR PAYMENT'] for r in result['settlement_preview']['lines']]
        response=HttpResponse(workbook_bytes(rows,['序号','候选编码','数量','单位','候选单价','演示金额','性质']),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition']='attachment; filename="framework-hypothesis-only.xlsx"'
        return response
    return render(request, 'demo/preview.html', {'result': result, 'nav': 'framework','preview_key':request.GET.get('key')})

@require_GET
@registry_login_required
def review(request):
    return render(request, 'demo/review.html', {'rows': records(), 'nav': 'review'})

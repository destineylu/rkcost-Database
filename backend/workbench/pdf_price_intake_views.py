"""Official Registry structured PDF cost intake lookup; machine observations
stay unapproved and cannot be quoted as confirmed contract unit rates.
All item access follows pre-existing machine/V9 per-PDF source grants.
"""
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import render
from django.views.decorators.http import require_GET
from backend.core.models import MachinePriceIntake
from .machine_catalog_views import scoped_sources

@require_GET
@login_required(login_url='/login/')
def intake(request):
    allowed=scoped_sources(request)
    rows=MachinePriceIntake.objects.all()
    if allowed is not None:rows=rows.filter(source_sha256__in=allowed)
    q=request.GET.get('q','').strip()[:100]
    source=request.GET.get('source','').strip()[:30]
    group=request.GET.get('group','').strip()[:120]
    status=request.GET.get('status','all')
    if status not in ('all','priority','hold'):status='all'
    if q:rows=rows.filter(Q(item_name__icontains=q)|Q(source_id__icontains=q)|Q(unit_raw__icontains=q))
    if source:rows=rows.filter(source_id=source)
    if group:rows=rows.filter(group_key=group)
    if status=='priority':rows=rows.filter(preliminary_preflight='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT')
    elif status=='hold':rows=rows.exclude(preliminary_preflight='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT')
    page=Paginator(rows.select_related('source_placement').order_by('source_id','page','source_placement__printed_machine_row_number','source_record_id'),30).get_page(request.GET.get('page'))
    return render(request,'workbench/pdf_price_intake.html',{
       'nav':'prices','q':q,'source':source,'group':group,'status':status,
       'page':page,'total':page.paginator.count})

@require_GET
@login_required(login_url='/login/')
def intake_detail(request,item_id):
    allowed=scoped_sources(request)
    row=MachinePriceIntake.objects.select_related('evidence','occurrence__asset','source_placement').filter(pk=item_id).first()
    if row is None or (allowed is not None and row.source_sha256 not in allowed):raise Http404
    if row.evidence.occurrence_id!=row.occurrence_id or row.occurrence.asset.sha256!=row.source_sha256:
        raise Http404('Data provenance differs')
    return render(request,'workbench/pdf_price_intake_detail.html',{'nav':'prices','row':row})

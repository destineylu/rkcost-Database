"""Existing prior-Excel batch 002 price rows, queryable from real Registry.

Authorized price candidates, not approved historical contract rates. No upload
or external filesystem access from HTTP input. Views are strictly read-only.
"""
from django.contrib.auth.decorators import login_required,permission_required
from django.db.models import Q
from django.core.paginator import Paginator
from django.shortcuts import render
from django.http import Http404
from django.views.decorators.http import require_GET
from backend.core.models import ExcelPriceIntake

@require_GET
@login_required(login_url='/login/')
@permission_required('core.view_excelpriceintake',raise_exception=True)
def index(request):
    results=ExcelPriceIntake.objects.all()
    query=request.GET.get('q','').strip()[:100]
    source_id=request.GET.get('source','').strip()[:30]
    amt=request.GET.get('amount','all')
    if amt not in ('all','EXACT_MATCH','DISPLAY_ROUNDING_ONLY'):amt='all'
    if query:
        results=results.filter(Q(item_name__icontains=query)|
              Q(specification__icontains=query)|Q(source_id__icontains=query)|
              Q(worksheet__icontains=query))
    if source_id:results=results.filter(source_id__iexact=source_id)
    if amt!='all':results=results.filter(amount_validation=amt)
    page=Paginator(results.order_by('source_id','worksheet','original_row','extraction_record_id'),30).get_page(request.GET.get('page'))
    return render(request,'workbench/excel_price_intake.html',{
        'nav':'excel_price_intake','q':query,'source':source_id,
        'amount':amt,'page':page,'result_count':page.paginator.count})

@require_GET
@login_required(login_url='/login/')
@permission_required('core.view_excelpriceintake',raise_exception=True)
def detail(request,item_id):
    row=ExcelPriceIntake.objects.filter(pk=item_id).first()
    if row is None:raise Http404
    return render(request,'workbench/excel_price_intake_detail.html',{
        'nav':'excel_price_intake','row':row})

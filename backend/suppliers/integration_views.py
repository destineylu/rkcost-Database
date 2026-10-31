from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render,get_object_or_404
from django.views.decorators.http import require_GET
from .models import SupplierProject,SupplierContract,SupplierQuoteSource
from .services import scoped_suppliers,supplier_scope
from .views import require_view


@login_required
@require_GET
def projects(request):
    require_view(request.user)
    qs=SupplierProject.objects.all()
    if supplier_scope(request.user) is not None:
        qs=qs.filter(supplier_contracts__supplier__in=scoped_suppliers(request.user)).distinct()
    project=None;contracts=[]
    if request.GET.get('project'):
        project=get_object_or_404(qs,pk=request.GET['project'])
        contracts=SupplierContract.objects.filter(project=project,supplier__in=scoped_suppliers(request.user))
    return render(request,'suppliers/projects.html',{'projects':qs,'project':project,'contracts':contracts,'nav':'projects'})


@login_required
@require_GET
def prices(request,supplier_id):
    require_view(request.user)
    supplier=get_object_or_404(scoped_suppliers(request.user),pk=supplier_id)
    links=SupplierQuoteSource.objects.filter(supplier=supplier).select_related('contract','project')
    contract=None
    if request.GET.get('contract'):
        contract=get_object_or_404(SupplierContract,supplier=supplier,pk=request.GET['contract']);links=links.filter(contract=contract)
    from backend.ingestion.unified_prices import unified_queryset
    keys=list(links.values_list('excel_source_id',flat=True))
    # Explicit source ownership delegates only these sources to this supplier view.
    params=request.GET.copy();params.pop('contract',None)
    rows=unified_queryset(params,source_keys=keys)
    page=Paginator(rows,40).get_page(request.GET.get('page'))
    import uuid
    page.object_list=[{**r,'item_id':str(uuid.UUID(r['item_id']))} for r in page.object_list]
    return render(request,'suppliers/prices.html',{'supplier':supplier,'contract':contract,
        'links':links,'page':page,'nav':'supplier_dashboard'})

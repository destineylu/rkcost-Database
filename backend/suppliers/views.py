import json
import uuid
from datetime import datetime
from django.conf import settings
from django.db import transaction
from django.db.models import Q,Count
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render,redirect,get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_http_methods,require_GET
from backend.core.models import ExcelPriceIntake
from .models import (Supplier,SupplierProject,SupplierContract,ContractAdjustment,
                     SupplierQuoteSource,SupplierChangeLog,CATEGORIES,PROJECT_TYPES)
from .services import effective_contracts,dashboard_stats,suppliers_summary,supplier_scope,scoped_suppliers
from .forms import FORMS

def require_view(user):
    if not user.has_perm('suppliers.view_supplier'):
        raise PermissionDenied('没有供应商看板访问权限')

def filter_params(request, supplier=None):
    raw={
       'year':request.GET.get('year','').strip(),
       'category':request.GET.get('category','').strip(),
       'region':request.GET.get('region','').strip(),
       'project_type':request.GET.get('project_type','').strip()}
    if raw['year']:
        if not raw['year'].isdigit() or len(raw['year'])!=4 or not 2000<=int(raw['year'])<=2100:
            raw['year']=''
        else:raw['year']=int(raw['year'])
    if raw['category'] not in dict(CATEGORIES):raw['category']=''
    if raw['project_type'] not in dict(PROJECT_TYPES):raw['project_type']=''
    if len(raw['region'])>120:raw['region']=''
    if supplier:raw['supplier']=supplier
    raw['_supplier_scope']=supplier_scope(request.user)
    return raw

def filters_context(actor):
    contracts=SupplierContract.objects.filter(supplier__in=scoped_suppliers(actor))
    projects=SupplierProject.objects.filter(supplier_contracts__in=contracts).distinct() if supplier_scope(actor) is not None else SupplierProject.objects.all()
    return {'categories':CATEGORIES,'project_types':PROJECT_TYPES,
            'years':sorted({d.year for d in contracts.filter(record_state='verified',signed_date__isnull=False).values_list('signed_date',flat=True)},reverse=True),
            'regions':sorted(x for x in projects.values_list('region',flat=True).distinct() if x)}

def common_context(request, filters):
    return {'nav':'supplier_dashboard','filters':filters,**filters_context(request.user)}

@require_GET
@login_required
def dashboard(request):
    require_view(request.user)
    filters=filter_params(request)
    result=effective_contracts(filters)
    period='quarter' if request.GET.get('trend')=='quarter' else 'year'
    metrics=dashboard_stats(result,period=period)
    grouped=suppliers_summary(filters)
    selected_ids={r['contract'].supplier_id for r in result}
    supplier_qs=scoped_suppliers(request.user)
    if any(v for k,v in filters.items() if k!='_supplier_scope'):supplier_qs=supplier_qs.filter(pk__in=selected_ids)
    suppliers=list(supplier_qs.order_by('name'))
    for supplier in suppliers:
        supplier.metrics=grouped.get(supplier.id)
    suppliers.sort(key=lambda x:(-(x.metrics or {}).get('total_amount',0),x.name))
    context=common_context(request,filters)
    context.update({'metrics':metrics,'period':period,'suppliers':suppliers,'has_verified_data':bool(result),
       'pending_contracts':SupplierContract.objects.filter(record_state='draft',supplier__in=scoped_suppliers(request.user)).count(),
       'supplier_total':scoped_suppliers(request.user).count(),
       'quote_sources_count':SupplierQuoteSource.objects.filter(supplier__in=scoped_suppliers(request.user)).count()})
    from .models import BusinessMasterCandidate
    context['candidate_counts']={'supplier':BusinessMasterCandidate.objects.filter(kind='supplier').count(),
                                 'contract':BusinessMasterCandidate.objects.filter(kind='contract').count()}
    peak=max([p['amount'] for p in metrics.get('trend',[])] or [0])
    for point in metrics.get('trend',[]):point['w']=round(point['amount']*10/peak) if peak else 0
    from backend.workbench.supplier_mgmt_views import overview_summary
    context.update(overview_summary(request.user))
    return render(request,'suppliers/dashboard.html',context)

@require_GET
@login_required
def supplier_detail(request,supplier_id):
    require_view(request.user)
    supplier=get_object_or_404(scoped_suppliers(request.user),pk=supplier_id)
    filters=filter_params(request,supplier_id)
    records=effective_contracts(filters)
    period='quarter' if request.GET.get('trend')=='quarter' else 'year'
    metrics=dashboard_stats(records,period=period)
    quote_links=list(SupplierQuoteSource.objects.filter(supplier=supplier).select_related('project'))
    rows_by_source={r['source_id']:r['n'] for r in ExcelPriceIntake.objects.filter(
        source_id__in=[a.excel_source_id for a in quote_links]).values('source_id')
        .annotate(n=Count('id'))}
    for link in quote_links:
        if link.excel_source_id.startswith('NATIVE:'):
            from backend.core.models import NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence
            link.row_count=NativeExcelPriceCandidate.objects.filter(source_id=link.excel_source_id[7:]).count()+NativeExcelPartialPriceEvidence.objects.filter(source_id=link.excel_source_id[7:]).count()
        elif link.excel_source_id.startswith('PDF:'):
            from backend.core.models import MachinePriceIntake
            link.row_count=MachinePriceIntake.objects.filter(source_sha256=link.excel_source_id[4:]).count()
        else:link.row_count=rows_by_source.get(link.excel_source_id,0)
    context=common_context(request,filters)
    context.update({'supplier':supplier,'metrics':metrics,'period':period,'contracts':records,
                    'quote_links':quote_links,'has_verified_data':bool(records),
                    'all_contracts':supplier.contracts.count(),'pending_contract_rows':supplier.contracts.exclude(record_state='verified').select_related('project')})
    return render(request,'suppliers/detail.html',context)

@require_GET
@login_required
def contracts(request):
    require_view(request.user)
    filters=filter_params(request)
    supplier_raw=request.GET.get('supplier','')
    try:
        supplier_id=uuid.UUID(supplier_raw) if supplier_raw else None
    except ValueError:supplier_id=None
    if supplier_id:filters['supplier']=supplier_id
    detail_rows=effective_contracts(filters)
    lifecycle=request.GET.get('lifecycle','')
    if lifecycle in ('executing','completed','not_started'):
        detail_rows=[r for r in detail_rows if r['contract'].lifecycle==lifecycle]
    else:lifecycle=''
    show=request.GET.get('show','verified')
    if show not in ('verified','draft','void'):show='verified'
    if show=='verified':
        contract_rows=detail_rows
    else:
        qs=SupplierContract.objects.select_related('supplier','project').filter(record_state=show)
        if supplier_scope(request.user) is not None:qs=qs.filter(supplier_id__in=supplier_scope(request.user))
        if supplier_id:qs=qs.filter(supplier_id=supplier_id)
        if filters.get('year'):qs=qs.filter(signed_date__year=filters['year'])
        if filters.get('category'):qs=qs.filter(business_category=filters['category'])
        if filters.get('region'):qs=qs.filter(project__region=filters['region'])
        if filters.get('project_type'):qs=qs.filter(project__project_type=filters['project_type'])
        contract_rows=[{'contract':c,'adjustments':[],'base_amount':c.base_amount,'delta':None,'effective_amount':None} for c in qs]
    context=common_context(request,filters)
    context.update({'contracts':Paginator(contract_rows,30).get_page(request.GET.get('page')),
        'show':show,'lifecycle':lifecycle,'suppliers':scoped_suppliers(request.user).order_by('name'),'supplier_filter':str(supplier_id or '')})
    return render(request,'suppliers/contracts.html',context)

@require_GET
@login_required
def contract_detail(request,contract_id):
    require_view(request.user)
    contract=get_object_or_404(SupplierContract.objects.select_related('supplier','project').filter(supplier__in=scoped_suppliers(request.user)),pk=contract_id)
    adjustments=list(contract.adjustments.all())
    base=contract.base_amount
    valid_delta=sum((r.amount_delta for r in adjustments if r.record_state=='verified'),start=__import__('decimal').Decimal('0.00'))
    total=(base+valid_delta) if contract.record_state=='verified' else None
    return render(request,'suppliers/contract_detail.html',{'nav':'supplier_dashboard','contract':contract,
        'adjustments':adjustments,'delta':valid_delta,'effective_amount':total,
        'price_sources':contract.price_sources.all()})

def _audit(actor,operation,obj):
    from django.forms.models import model_to_dict
    snapshot=json.loads(json.dumps(model_to_dict(obj),default=str,ensure_ascii=False))
    SupplierChangeLog.objects.create(actor=actor,action=operation,
        object_type=type(obj).__name__,object_id=obj.pk,snapshot=snapshot)

@require_http_methods(['GET','POST'])
@login_required
def edit(request,kind,object_id=None):
    if kind not in FORMS:raise Http404
    model,form_class,label=FORMS[kind]
    require_view(request.user)
    if settings.WORKBENCH_MODE!='registry':raise PermissionDenied('仅正式Registry可保存供应商业务记录')
    is_edit=object_id is not None
    permission=f'suppliers.{"change" if is_edit else "add"}_{model._meta.model_name}'
    if not request.user.has_perm(permission):raise PermissionDenied('没有当前台账的录入权限')
    scoped=model.objects.all()
    if supplier_scope(request.user) is not None:
        if kind=='quotation':raise PermissionDenied('限定供应商身份不能自行授予价格来源归属')
        if not is_edit and kind in ('supplier','project'):raise PermissionDenied('限定身份不能新建其他供应商或全局项目')
        lookup={'supplier':'pk__in','contract':'supplier__in','adjustment':'contract__supplier__in',
                'quotation':'supplier__in','project':'supplier_contracts__supplier__in'}[kind]
        scoped=scoped.filter(**{lookup:scoped_suppliers(request.user)}).distinct()
    obj=get_object_or_404(scoped,pk=object_id) if is_edit else None
    if request.method=='POST':
        form=form_class(request.POST,instance=obj)
        restrict_form(form,request.user)
        if form.is_valid():
            old={}
            if obj is not None and kind in ('contract','adjustment') and obj.record_state=='verified':
                from django.forms.models import model_to_dict
                old=model_to_dict(obj)
                allow={'notes','lifecycle','record_state'} if kind=='contract' else {'notes','record_state'}
                edits=[k for k in form.changed_data if k not in allow]
                if edits:form.add_error(None,'已核实合同的关键金额、供应商及来源不可覆盖；请通过补充协议变更，或将原记录作废后重新录入。')
            if not form.errors:
                with transaction.atomic():
                    record=form.save()
                    _audit(request.user,'update' if is_edit else 'create',record)
                messages.success(request,f'{label}已保存；未确认的台账不计入合同金额统计。')
                if kind in ('contract','adjustment'):
                    return redirect('workbench:supplier_contract_detail',
                                    contract_id=record.contract_id if kind=='adjustment' else record.pk)
                if kind=='supplier':return redirect('workbench:supplier_detail',supplier_id=record.pk)
                return redirect('workbench:supplier_dashboard')
    else:
        initial={}
        if kind=='contract' and request.GET.get('supplier'):initial['supplier']=request.GET['supplier']
        if kind=='adjustment' and request.GET.get('contract'):initial['contract']=request.GET['contract']
        if kind=='quotation' and request.GET.get('supplier'):initial['supplier']=request.GET['supplier']
        form=form_class(instance=obj,initial=initial)
        restrict_form(form,request.user)
    return render(request,'suppliers/edit.html',{'nav':'supplier_dashboard','form':form,'kind':kind,
            'label':label,'existing':is_edit,'record':obj})


def restrict_form(form,actor):
    if supplier_scope(actor) is None:return
    if 'supplier' in form.fields:form.fields['supplier'].queryset=scoped_suppliers(actor)
    if 'contract' in form.fields:form.fields['contract'].queryset=SupplierContract.objects.filter(supplier__in=scoped_suppliers(actor))
    if 'project' in form.fields:
        form.fields['project'].queryset=SupplierProject.objects.filter(supplier_contracts__supplier__in=scoped_suppliers(actor)).distinct()

@require_http_methods(['GET','POST'])
@login_required
def import_ledger(request):
    require_view(request.user)
    if settings.WORKBENCH_MODE!='registry' or not request.user.has_perm('suppliers.add_suppliercontract'):
        raise PermissionDenied('需要供应商合同台账写入权限')
    if supplier_scope(request.user) is not None:raise PermissionDenied('限定供应商身份不能执行跨供应商批量导入')
    result=None;error=None
    if request.method=='POST':
        try:
            from .spreadsheet_import import import_file
            uploaded=request.FILES.get('file')
            if uploaded is None:raise ValueError('请选择Excel或CSV台账')
            result=import_file(uploaded,request.POST.get('kind',''),request.user)
            messages.success(request,'导入成功：'+str(result['created'])+'条新业务台账；原有记录未被覆盖。')
        except Exception as exc:
            error=str(exc)
    return render(request,'suppliers/import.html',{'nav':'supplier_dashboard',
        'result':result,'error':error,'kinds':[('supplier','供应商档案'),('project','合作项目'),
            ('contract','主合同台账'),('adjustment','补充协议金额调整'),('quotation','Excel报价来源关联')]})

@require_GET
@login_required
def download_template(request,kind):
    """Fixed allowlisted workbook template; no arbitrary filesystem URLs."""
    if kind not in FORMS:raise Http404
    require_view(request.user)
    from django.http import FileResponse
    from pathlib import Path
    path=Path(__file__).resolve().parent/'resources'/(kind+'.xlsx')
    if not path.is_file():raise Http404
    return FileResponse(path.open('rb'),as_attachment=True,filename=kind+'-supplier-ledger.xlsx',
      content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

"""One real frozen batch, existing human review pages, live quality report."""
import uuid
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods, require_GET
from django.contrib import messages
from django.db import transaction
from backend.core.models import AuditEvent
from backend.pricing.review_batch import progress, quality_report
from backend.ingestion.storage import IngestionError


@login_required
@require_http_methods(['GET','POST'])
def index(request):
    try:
        batch=progress(request.user)
        if request.method=='POST':
            if request.POST.get('human_checked')!='yes' or not request.POST.get('reason','').strip() or len(request.POST.get('reason',''))>5000:
                raise IngestionError('batch_human_check_required')
            with transaction.atomic():
                # SQLite writer lock before computing the exact package state.
                from backend.core.models import SourceOccurrence
                from django.db.models import F
                source=SourceOccurrence.objects.order_by('id').first()
                SourceOccurrence.objects.filter(pk=source.pk).update(registry_id=F('registry_id'))
                batch=progress(request.user)
                package=next((p for p in batch['packages'] if p['id']==request.POST.get('contract_id')),None)
                if not package or not package['complete'] or package['result_sha256']!=request.POST.get('result_sha256'):
                    raise IngestionError('batch_package_changed')
                key=uuid.uuid5(uuid.NAMESPACE_URL, batch['manifest']['batch_id']+package['id']+package['result_sha256']+str(request.user.pk))
                AuditEvent.objects.get_or_create(actor=request.user,idempotency_key=key,defaults={
                    'operation':'price.batch.package_check','entity_type':'ContractVersion','entity_id':package['id'],
                    'payload':{'batch_id':batch['manifest']['batch_id'],'contract_id':package['id'],
                        'result_sha256':package['result_sha256'],'counts':package['counts'],'stats':package['stats'],
                        'reason':request.POST['reason'].strip(),'actor_kind':'human'}})
            messages.success(request,'已保存该合同包本人质量检查；后续修订变化会要求重新检查。')
            return redirect('workbench:review_batch')
    except IngestionError as exc:
        return render(request,'workbench/error.html',{'message':'批次不可用，或合同包尚未全部人工处理/已变化。需要本人检查和结论。('+exc.code+')'},status=409)
    contract=request.GET.get('contract','');group=request.GET.get('group','');state=request.GET.get('state','')
    selected=[r for r in batch['rows'] if (not contract or r['contract_id']==contract) and (not group or r['group']==group) and (not state or r['status']==state)]
    for r in selected:r['price']=r['meta']['fields']['unit_price_raw']['value'] if r['meta'] else r['entry']['packet']['unit_price_candidate'] if r['entry'] else None
    from django.core.paginator import Paginator
    page=Paginator(selected,25).get_page(request.GET.get('page'))
    params=request.GET.copy();params.pop('page',None)
    return render(request,'workbench/review_batch.html',{'nav':'review_batch','batch':batch,'page':page,
        'contract_filter':contract,'group_filter':group,'state_filter':state,'page_query':params.urlencode(),
        'groups':list(dict.fromkeys(r['group'] for r in batch['rows']))})


@login_required
@require_GET
def report(request):
    try:data=quality_report(request.user)
    except IngestionError:return render(request,'workbench/error.html',{'message':'当前账号或批次不可用。'},status=404)
    if request.GET.get('format')=='json':
        response=JsonResponse(data,json_dumps_params={'ensure_ascii':False,'indent':2})
        response['Content-Disposition']='attachment; filename="human-confirmed-price-dataset-report.json"'
        return response
    return render(request,'workbench/batch_report.html',{'nav':'review_batch','report':data})

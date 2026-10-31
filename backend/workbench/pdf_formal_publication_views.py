"""Real human-only PDF historical-price publishing UI.

The POST is explicit, CSRF-protected, source-scoped and atomic. A GET previews
exact blockers and cannot write publication records.
"""
import sqlite3
import uuid

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied,ValidationError
from django.http import Http404
from django.contrib import messages
from django.shortcuts import render,redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from backend.core.models import ContractVersion,UNIT_IDS
from backend.catalog.authority import readable
from .machine_catalog_views import readonly,scoped_sources
from .pdf_formal_publication import gather_requirements,publish,ALLOWED_INPUTS,BUSINESS_KEYS
from .pdf_price_business_signoffs import sign_business,load

@require_http_methods(['GET','POST'])
@login_required(login_url='/login/')
def publication(request,kind,record_id):
    if kind not in ('draft','supplement') or settings.WORKBENCH_MODE!='registry':
        raise Http404
    allowed=scoped_sources(request)
    table='observations' if kind=='draft' else 'supplemental_candidates'
    key='draft_id' if kind=='draft' else 'candidate_id'
    c=readonly()
    try:
        row=c.execute(f'SELECT {key} AS record_id,source_sha256,source_id,page,item_name,unit,quantity,unit_price,amount FROM {table} WHERE {key}=?',(record_id,)).fetchone()
        if row is None or allowed is not None and row['source_sha256'] not in allowed:
            raise Http404
        record=dict(row)
    finally:c.close()
    actor=request.user
    is_publisher=actor.has_perm('core.publish_price') and not actor.username.startswith('system-')
    action=request.POST.get('action','publish') if request.method=='POST' else None
    if request.method=='POST':
        required='core.publish_price' if action=='publish' else ('core.review_v9_stage' if action=='business_first' else 'core.add_reviewdecision' if action=='business_second' else None)
        if not required or not actor.has_perm(required) or actor.username.startswith('system-'):
            raise PermissionDenied('Required real business approval role is missing')
    contracts=[v for v in ContractVersion.objects.select_related('cluster').order_by('name','version') if readable(actor,v)]
    chosen=request.POST.get('contract_id') if request.method=='POST' else request.GET.get('contract_id')
    if chosen:
        try:uid=uuid.UUID(chosen)
        except (ValueError,TypeError):uid=None
        if uid is None or not any(v.id==uid for v in contracts):
            raise Http404('Contract not available')
    diagnostics=gather_requirements(kind,record_id,actor,chosen)
    if request.method=='POST':
        if request.POST.get('explicit_approval')!='yes':
            return render(request,'workbench/error.html',{'message':'必须由真实审核人本人明确勾选已阅读的证明'},status=400)
        if action in ('business_first','business_second'):
            fields={k:request.POST.get(k,'') for k in BUSINESS_KEYS}
            try:
                outcome=sign_business(actor=actor,stage='first' if action=='business_first' else 'second',
                    kind=kind,record_id=record_id,fields=fields,reason=request.POST.get('review_reason',''))
            except (ValueError,ValidationError,sqlite3.Error) as exc:
                return render(request,'workbench/error.html',{'message':'完整业务字段审核未保存：'+str(exc)},status=409)
            messages.success(request,'已保存人工审核的完整业务字段签署，不代表发布完成。')
            response=redirect('workbench:pdf_formal_publication',kind=kind,record_id=record_id)
            response['Location']+='?contract_id='+str(fields['contract_id'])
            return response
        payload={field:request.POST.get(field,'') for field in ALLOWED_INPUTS}
        try:
            result=publish(kind,record_id,actor,payload)
        except (ValueError,ValidationError,sqlite3.Error) as exc:
            return render(request,'workbench/error.html',{'message':'未发布该PDF价格：'+str(exc)},status=409)
        messages.success(request,'正式价格已通过完整审核和合同权限检查，写入Registry：'+result['publication_id'])
        return redirect('workbench:pdf_release_readiness')
    actual_signoffs=load(kind,record_id)
    business_defaults={}
    if actual_signoffs.get('first'):
        import json
        business_defaults=json.loads(actual_signoffs['first']['fields_json'])
    source_ready=bool(chosen and diagnostics['source_record'].get('eligible') and diagnostics['reviewed_evidence'])
    can_business_review=source_ready and (actor.has_perm('core.review_v9_stage') or actor.has_perm('core.add_reviewdecision'))
    return render(request,'workbench/pdf_formal_publication.html',{
        'record':record,'kind':kind,'record_id':record_id,'contract_choices':contracts,
        'contract_id':chosen,'diagnostics':diagnostics,
        'unit_choices':UNIT_IDS,'can_publish':is_publisher,
        'can_business_review':can_business_review,'business_signoffs':actual_signoffs,
        'business_defaults':business_defaults,
        'idempotency_key':str(uuid.uuid4()),'nav':'machine_catalog'})

import hashlib,uuid
from pathlib import Path
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required,permission_required
from django.http import HttpResponse
from django.shortcuts import render,redirect
from django.views.decorators.http import require_POST,require_GET,require_http_methods
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from backend.ingestion.storage import IngestionError
from backend.quotation import services as quotes
from .quotation_views import message


@login_required
@require_POST
def candidates(request,quote_id):
    from .unified_price_views import READ_PERMS,pdf_scope
    if not request.user.has_perms(READ_PERMS):return HttpResponse('没有价格来源查询权限',status=403)
    from backend.ingestion.unified_prices import unified_queryset
    try:
        selections=[request.POST['single_selection']] if request.POST.get('single_selection') else request.POST.getlist('selection')
        if not 1<=len(selections)<=100:quotes.fail('请选择1至100条价格。')
        records=[]
        for selection in dict.fromkeys(selections):
            kind,rid=selection.split(':',1);uuid.UUID(rid)
            record=unified_queryset({'kind':kind,'record':rid},allowed_pdf=pdf_scope(request)).first()
            if not record:quotes.fail('所选价格不可访问、已折叠或不存在。')
            records.append(record)
        quotes.reference_candidates(request.user,quote_id,request.POST.get('version'),records,
            request.POST.get('request_key'),request.POST.get('reference_ack')=='yes',replace_line=request.POST.get('replace') or None)
        messages.success(request,'已保存来源并标记为“人工参考，未批准”。请核对本次工程量；这不是已批准历史单价引用。')
        response=redirect('workbench:quote_detail',quote_id=quote_id)
        replaced=request.POST.get('replace')
        focused = replaced
        if not focused and request.POST.get('single_selection'):
            # Per-row quote selection should return to the adopted line just
            # like the narrow approved-price '引用' workflow.
            identity = 'REFERENCE:' + selections[0]
            line = next((line for line in quotes.owned(request.user, quote_id).lines.all()
                         if line.reference_snapshot.get('candidate_id') == identity), None)
            if line:
                focused = str(line.id)
        if focused:response['Location']+='?focus='+focused+'#quote-line-'+focused
        return response
    except (IngestionError,ValidationError,ValueError,TypeError) as exc:
        return render(request,'workbench/error.html',{'message':message(exc)},status=400)


REGULATION_HINTS={'safety':'例：依据北京市安全文明施工费现行规定，按人工费＋机械费×费率核定为××元',
                  'fees':'例：现行北京清单计价规费已含于综合单价；农民工工伤保险按项目参保，不另计/另计××元',
                  'tax':'例：施工方为一般纳税人、一般计税，增值税税率9%（合同约定）'}
FEE_FIELDS=['tax_basis','tax_rate','tax_method','measures_amount','measures_rate','safety_rate','other_measures_rate',
            'fees_rate','other_items_amount','fee_category','safety_amount','notes']


@login_required
@require_http_methods(['GET','POST'])
def options(request,quote_id):
    """费用测算: recommended rates from real fee samples, live recalculation, and the samples behind them."""
    from backend.quotation import fee_calibration,fee_samples
    try:
        quote=quotes.owned(request.user,quote_id)
        if request.method=='POST':
            values={k:request.POST.get(k,'') for k in FEE_FIELDS}
            values['tax_basis']='unset'      # a chosen taxation method sets the basis and its statutory rate
            regulation={item:request.POST.get('reg_'+item,'') for item in quotes.REGULATED
                        if request.POST.get('reg_'+item+'_checked')=='yes'}
            quotes.configure(request.user,quote_id,request.POST.get('version'),regulation=regulation,**values)
            messages.success(request,'费用参数已保存，报价汇总已按新费率重新计算。')
            return redirect('workbench:quote_detail',quote_id=quote_id)
        options=quote.pricing_options
        category=request.GET.get('category') or options.get('fee_category') or None
        result=quotes.summary(quote)
        calibration=fee_calibration.calibrate(quote,result,user=request.user,category=category)
        pricing=quotes.pricing_summary(quote,result,calibration)
        defaults={k:format(v.normalize(),'f') for k,v in quotes.fee_defaults().items()}
        recommended=calibration['recommended']
        data={'base':result['total'],'complete':result['complete'],'tax_exempt':pricing['estimate']['tax_exempt'],
              'fee_base':pricing['estimate']['fee_base'],'defaults':defaults,
              'recommended':{k:(format(v,'f') if v is not None else '') for k,v in recommended.items()} if recommended else None,
              'safety_min':format(calibration['stats']['safety']['min'],'f') if calibration['stats']['safety'] else '',
              'methods':{k:v[1] for k,v in quotes.TAX_METHODS.items()}}
        return render(request,'workbench/quote_options.html',{'quote':quote,'options':options,'nav':'quotations',
            'defaults':defaults,'calibration':calibration,'pricing':pricing,'estimate':pricing['estimate'],'result':result,
            'samples':[r for r in fee_calibration.sample_rows(calibration) if r['tier']!='其他类别'],
            'other_samples':[r for r in fee_calibration.sample_rows(calibration) if r['tier']=='其他类别'],'stats':calibration['stats'],'fee_data':data,
            'categories':[(k,v) for k,v in fee_samples.CATEGORY_LABELS.items()],
            'selected_category':calibration['category'],'tax_methods':[(k,v[2]) for k,v in quotes.TAX_METHODS.items()],
            'regulation_items':[(key,label,REGULATION_HINTS[key],pricing['estimate']['regulation'].get(key))
                                for key,label in quotes.REGULATED.items()]})
    except (IngestionError,ValidationError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=400)


@require_GET
def fee_javascript(request):
    from django.http import FileResponse
    return FileResponse((Path(__file__).parent/'static/workbench/fee-calculator.js').open('rb'),content_type='text/javascript')


@login_required
@require_GET
def export(request,quote_id):
    from backend.quotation.export import export_quote
    try:
        quote=quotes.owned(request.user,quote_id);version=quote.version;content=export_quote(quote)
        quote.refresh_from_db()
        if quote.version!=version:quotes.fail('导出时草稿发生修改，请重新导出。')
        response=HttpResponse(content,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition']=f'attachment; filename="quotation-v{version}.xlsx"'
        return response
    except (IngestionError,ValidationError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=400)


@login_required
@require_GET
def history(request,quote_id):
    from backend.core.models import AuditEvent
    try:
        quote=quotes.owned(request.user,quote_id)
        events=AuditEvent.objects.filter(entity_id=quote.pk,entity_type='QuoteDraft',actor=request.user).order_by('-created_at')
        from backend.quotation.history import describe,removed_lines
        events=list(events)
        current={str(line_id) for line_id in quote.lines.values_list('id',flat=True)}
        for event in events:
            event.changes=describe((event.payload or {}).get('before'),(event.payload or {}).get('after'))
            event.removed=removed_lines(event.payload.get('before'),event.payload.get('after'),current) if event.operation=='quotation.remove' else []
        return render(request,'workbench/quote_history.html',{'quote':quote,'events':events,'nav':'quotations'})
    except (IngestionError,ValidationError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=404)


@login_required
@require_POST
def restore_line(request,quote_id):
    try:
        line=quotes.restore_line(request.user,quote_id,request.POST.get('version'),request.POST.get('event'),request.POST.get('line'))
        messages.success(request,'子目已恢复到原位置，工程量、单价和来源与删除前一致。')
        response=redirect('workbench:quote_detail',quote_id=quote_id)
        response['Location']+='?focus='+str(line.pk)+'#quote-line-'+str(line.pk)
        return response
    except (IngestionError,ValidationError,ValueError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=400)


@login_required
@require_http_methods(['GET','POST'])
def import_boq(request,quote_id):
    from backend.quotation.boq import rows_from_boq,import_rows
    try:quote=quotes.owned(request.user,quote_id)
    except (IngestionError,ValidationError) as exc:return render(request,'workbench/error.html',{'message':message(exc)},status=404)
    from . import document_access as document_policy
    if document_policy.enabled() and not document_policy.is_admin(request.user):
        return approved_boq(request, quote)
    issues=[]
    if request.method=='POST':
        uploaded=request.FILES.get('file')
        try:
            if uploaded is None or uploaded.size>15*1024*1024 or Path(uploaded.name).suffix.lower() not in ('.xlsx','.xls','.xlsm'):
                quotes.fail('请选择15MB以内的原生Excel清单。')
            root=Path(settings.WORKBENCH_ROOT)/'quote-uploads';root.mkdir(exist_ok=True,parents=True)
            temp=root/(uuid.uuid4().hex+'.upload');sha=hashlib.sha256()
            try:
                with temp.open('xb') as stream:
                    for chunk in uploaded.chunks():sha.update(chunk);stream.write(chunk)
                digest=sha.hexdigest();path=root/(digest+Path(uploaded.name).suffix.lower())
                if path.exists():
                    from scripts.ingest_native_reorganized_excel import sha_file
                    if sha_file(path)!=digest:quotes.fail('已保存原件哈希异常，停止导入。')
                else:temp.replace(path)
                skipped=[];read_notes=[];rows,issues=rows_from_boq(path,skipped,read_notes)
                if issues:
                    # No silent partial success: user must resolve missing fields before importing.
                    quotes.fail('清单存在待核字段：'+'；'.join(issues[:8]))
                _,count=import_rows(request.user,quote_id,request.POST.get('version'),rows,sha256=digest,
                    original_name=uploaded.name,storage_path=str(path))
                messages.success(request,f'按原工作表和行顺序导入{count}条人工清单；缺单价保持未知。'+(f'已跳过{len(skipped)}个分类标题或汇总行（{"、".join(n for _,_,n in skipped[:4])}）。' if skipped else '')+''.join(read_notes[:2]))
                return redirect('workbench:quote_detail',quote_id=quote_id)
            finally:temp.unlink(missing_ok=True)
        except (IngestionError,ValidationError,ValueError,RuntimeError) as exc:issues=[message(exc)]
    return render(request,'workbench/quote_boq_upload.html',{'quote':quote,'issues':issues,'nav':'quotations'},status=400 if issues else 200)


def approved_boq(request, quote):
    """Consume reviewed originals without accepting a path or bypassing quarantine."""
    from django.core.exceptions import PermissionDenied
    from backend.core.document_models import DocumentUpload
    from . import document_access as access
    from .document_views import source
    from backend.quotation.boq import rows_from_boq, import_rows
    policy = access.Policy(request.user)
    uploads = list(DocumentUpload.objects.filter(status='approved', occurrence__isnull=False,
        reviewed_by__isnull=False, reviewed_at__isnull=False).exclude(reviewed_by_id=F('owner_id')).select_related('occurrence__asset','occurrence__cluster'))
    uploads = [u for u in uploads if Path(u.filename).suffix.lower() in ('.xlsx','.xls','.xlsm')
        and u.sha256 == u.occurrence.asset.sha256 and u.size_bytes <= 15*1024*1024
        and policy.allows('search',u.occurrence) and policy.allows('copy',u.occurrence)]
    issues=[]
    if request.method=='POST':
        item=next((u for u in uploads if str(u.pk)==request.POST.get('upload_id')),None)
        if item is None or request.FILES:
            access.audit(request.user,'boq_import_denied',quote_id=str(quote.pk))
            raise PermissionDenied('请选择已审核且获得检索和复制授权的Excel清单')
        try:
            path=source(item.occurrence)
            rows,issues=rows_from_boq(path,[],[])
            if issues:raise ValidationError('清单存在待核字段：'+'；'.join(issues[:8]))
            # Preserve the authorized original identity in every imported row.
            with transaction.atomic():
                current=DocumentUpload.objects.select_for_update().get(pk=item.pk)
                if current.status!='approved' or current.occurrence_id!=item.occurrence_id:
                    raise PermissionDenied('资料审核状态已变化，请重新选择')
                access.require(request.user,'search',item.occurrence)
                access.require(request.user,'copy',item.occurrence)
                _,count=import_rows(request.user,quote.pk,request.POST.get('version'),rows,
                    sha256=item.sha256,original_name=item.filename,storage_path=str(path),occurrence_id=item.occurrence_id)
                access.audit(request.user,'boq_import',item.occurrence,quote_id=str(quote.pk),rows=count)
            return redirect('workbench:quote_detail',quote_id=quote.pk)
        except (IngestionError,ValidationError,ValueError,OSError,RuntimeError) as exc:
            access.audit(request.user,'boq_import_rejected',item.occurrence,quote_id=str(quote.pk))
            issues=[message(exc)]
    return render(request,'workbench/quote_boq_upload.html',{'quote':quote,'issues':issues,
        'approved_uploads':uploads,'secure_import':True,'nav':'quotations'},status=400 if issues else 200)

"""Read-only inventory and candidate query for registered original Excel sources.

Never labels a candidate as approved. Numbers with arithmetic discrepancies
are accessible through an explicit filter and highlighted for independent QA.
"""
from django.contrib.auth.decorators import login_required,permission_required
from django.views.decorators.http import require_GET
from django.db.models import Q,Count
from django.core.paginator import Paginator
from django.http import Http404,FileResponse
from django.shortcuts import get_object_or_404,render
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPriceResolution

STAGES=[
 ('CONTRACT_ATTACHMENT','合同附件待核'),
 ('QUOTATION','报价待核'),('SUPPLEMENT','补充协议待核'),
 ('SETTLEMENT','结算待核'),('BID_SUBMISSION','投标报价'),
 ('BID_COMPARISON','评标清标比价'),('TENDER_BASE','招标基准'),
 ('CHANGE','工程变更'),('BUDGET','预算或测算'),('OTHER','其他')]
CHECKS=[
 ('MONEY_MATCH','数量×单价与合价一致'),
 ('MONEY_MISMATCH_REVIEW','金额不一致，需原表复核'),
]
@require_GET
@login_required
@permission_required('core.view_nativeexcelpricecandidate',raise_exception=True)
def prices(request):
    qs=NativeExcelPriceCandidate.objects.select_related('source','technical_resolution').exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
    q=request.GET.get('q','').strip()[:100]
    stage=request.GET.get('stage','').strip()
    amount=request.GET.get('amount','MONEY_MATCH')
    building=request.GET.get('building','').strip()
    source=request.GET.get('source','').strip()
    if stage not in dict(STAGES):stage=''
    if amount not in ('MONEY_MATCH','MONEY_MISMATCH_REVIEW','all'):amount='MONEY_MATCH'
    if building not in ('A座','B座','C座','UNKNOWN'):building=''
    if q:qs=qs.filter(Q(item_name__icontains=q)|Q(specification__icontains=q)|
                       Q(source__relative_path__icontains=q)|Q(source__contract_codes_candidate__icontains=q))
    if stage:qs=qs.filter(source__document_stage_candidate=stage)
    if building:qs=qs.filter(building=building)
    if amount=='MONEY_MATCH':qs=qs.filter(Q(amount_check='MONEY_MATCH')|Q(technical_resolution__disposition='COLUMN_ALIGNED_ARITHMETIC'))
    elif amount=='MONEY_MISMATCH_REVIEW':qs=qs.filter(amount_check='MONEY_MISMATCH_REVIEW').exclude(technical_resolution__disposition='COLUMN_ALIGNED_ARITHMETIC')
    if source:
        try:
            import uuid
            sid=uuid.UUID(source)
            qs=qs.filter(source_id=sid)
        except ValueError:qs=qs.none()
    result_count=qs.count()
    page=Paginator(qs.order_by('source__relative_path','worksheet','source_row'),30).get_page(request.GET.get('page'))
    return render(request,'workbench/native_excel_price_list.html',{
        'nav':'native_excel_prices','page':page,'q':q,'stage':stage,'amount':amount,
        'building':building,'source_filter':source,'stages':STAGES,'checks':CHECKS,
        'total_count':NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').count(),
        'raw_count':NativeExcelPriceCandidate.objects.count(),
        'excluded_component_count':NativeExcelPriceResolution.objects.filter(disposition='COST_ANALYSIS_NOT_BOQ').count(),
        'corrected_count':NativeExcelPriceResolution.objects.filter(disposition='COLUMN_ALIGNED_ARITHMETIC').count(),
        'exact_count':NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
          .filter(Q(amount_check='MONEY_MATCH')|Q(technical_resolution__disposition='COLUMN_ALIGNED_ARITHMETIC')).count(),
        'mismatch_count':NativeExcelPriceCandidate.objects.filter(amount_check='MONEY_MISMATCH_REVIEW')
          .exclude(technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ','COLUMN_ALIGNED_ARITHMETIC']).count(),
        'source_count':NativeExcelSource.objects.count(),'result_count':result_count})

@require_GET
@login_required
@permission_required('core.view_nativeexcelpricecandidate',raise_exception=True)
def price_detail(request,item_id):
    row=get_object_or_404(NativeExcelPriceCandidate.objects.select_related('source','technical_resolution'),pk=item_id)
    return render(request,'workbench/native_excel_price_detail.html',{
        'nav':'native_excel_prices','row':row})

@require_GET
@login_required
def source_detail(request,source_id):
    origin=get_object_or_404(NativeExcelSource,pk=source_id)
    from pathlib import Path
    from django.core.exceptions import PermissionDenied
    from django.conf import settings
    from backend.catalog.policy import fresh_actor
    from backend.core.models import SourceGrant
    actor=fresh_actor(request.user)
    grant=SourceGrant.objects.filter(user=actor,revoked_at__isnull=True,
        occurrence__asset__sha256=origin.source_sha256,
        occurrence__original_path=str(Path(origin.original_root)/origin.relative_path)).select_related('occurrence__asset').first()
    if not actor or not (actor.has_perm('core.view_nativeexcelsource') or (actor.has_perm('core.view_nativeexcelpricecandidate') and grant)):
        raise PermissionDenied('需要来源查询权限，或本文件明确授权及价格资料查询权限')
    downloadable=bool(grant and grant.occurrence.asset.storage_key)
    if request.GET.get('download')=='original':
        if not downloadable:raise PermissionDenied('原件下载须具备本文件明确授权')
        from backend.ingestion.storage import LocalStorage,IngestionError
        asset=grant.occurrence.asset
        try:stream=LocalStorage(Path(settings.WORKBENCH_ROOT)/'evidence').open_verified(asset.storage_key,asset.sha256,asset.size_bytes)
        except IngestionError:raise Http404('受控原件校验失败')
        return FileResponse(stream,as_attachment=True,filename='source-'+asset.sha256[:16]+asset.extension,content_type='application/octet-stream')
    count=origin.price_rows.count()
    partial_count=origin.partial_price_rows.count()
    rows=Paginator(origin.price_rows.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').order_by('worksheet','source_row'),50).get_page(request.GET.get('page'))
    excluded_count=origin.price_rows.filter(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').count()
    return render(request,'workbench/native_excel_source_detail.html',{
        'nav':'native_excel_prices','origin':origin,'rows':rows,
        'candidate_count':count-excluded_count,'excluded_count':excluded_count,'partial_count':partial_count,'not_fully_parsed':count==excluded_count,'downloadable':downloadable})

@require_GET
@login_required
@permission_required('core.view_nativeexcelpartialpriceevidence',raise_exception=True)
def partial_prices(request):
    from backend.core.models import NativeExcelPartialPriceEvidence,PriceEvidenceRelation
    queryset=NativeExcelPartialPriceEvidence.objects.select_related('source')
    queryset=queryset.exclude(id__in=PriceEvidenceRelation.objects.filter(left_kind='PARTIAL',relation='EXACT_DUPLICATE').values('left_key'))
    available=list(queryset.values_list('evidence_kind',flat=True).distinct())
    kind=request.GET.get('kind','').strip()
    if kind not in available:kind=''
    q=request.GET.get('q','').strip()[:100]
    if q:queryset=queryset.filter(Q(item_name__icontains=q)|Q(specification__icontains=q)|
                Q(source__relative_path__icontains=q)|Q(source__contract_codes_candidate__icontains=q))
    if kind:queryset=queryset.filter(evidence_kind=kind)
    source_id=request.GET.get('source','').strip()
    if source_id:
        try:
            import uuid
            queryset=queryset.filter(source_id=uuid.UUID(source_id))
        except ValueError:queryset=queryset.none()
    page=Paginator(queryset.order_by('source__relative_path','worksheet','source_row'),40).get_page(request.GET.get('page'))
    total=NativeExcelPartialPriceEvidence.objects.exclude(id__in=PriceEvidenceRelation.objects.filter(left_kind='PARTIAL',relation='EXACT_DUPLICATE').values('left_key')).count()
    return render(request,'workbench/native_excel_partial_price_list.html',{
        'nav':'native_excel_partial','page':page,'q':q,'kind':kind,'source_id':source_id,'total':total,
        'count':page.paginator.count,'types':[(k,{
          'CURRENT_UNIT_PRICE_ONLY':'仅单价（无数量及合价）',
          'MISSING_MEASUREMENT_UNIT':'缺计量单位（金额校验一致）',
          'PREVIOUS_CONTRACT_PRICE_REFERENCE':'上期合同参考价（仅供追溯）',
          'EXPLICIT_PRICE_MISSING_UNIT':'原表缺计量单位，保持空白',
          'EXPLICIT_PRICE_MISSING_QTY_OR_AMOUNT':'缺数量或合价的独立单价',
          'UNVALIDATED_NUMERIC_PRICE_CONTEXT':'数量与合价口径待核'}.get(k,'原表独立价格列：'+k)) for k in sorted(available)],
        'unit_only':NativeExcelPartialPriceEvidence.objects.filter(evidence_kind='CURRENT_UNIT_PRICE_ONLY').count(),
        'no_unit':NativeExcelPartialPriceEvidence.objects.filter(unit_raw='').exclude(id__in=PriceEvidenceRelation.objects.filter(left_kind='PARTIAL',relation='EXACT_DUPLICATE').values('left_key')).count()})

@require_GET
@login_required
@permission_required('core.view_nativeexcelpartialpriceevidence',raise_exception=True)
def partial_detail(request,item_id):
    from backend.core.models import NativeExcelPartialPriceEvidence
    row=get_object_or_404(NativeExcelPartialPriceEvidence.objects.select_related('source'),pk=item_id)
    return render(request,'workbench/native_excel_partial_price_detail.html',{'nav':'native_excel_partial','row':row})

@require_GET
@login_required
@permission_required('core.view_nativeexcelpricecandidate',raise_exception=True)
def quality(request):
    from .pending_scope import limited
    if limited(request.user):
        from .pending_scope import quality_context
        return render(request,'workbench/native_excel_quality.html',quality_context(request.user))
    from backend.core.models import NativeExcelPartialPriceEvidence,ExcelIntegrationRun,PriceEvidenceRelation
    from backend.ingestion.native_excel_integration import VERSION
    groups=list(NativeExcelPriceCandidate.objects.filter(amount_check='MONEY_MISMATCH_REVIEW')
        .exclude(technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ','COLUMN_ALIGNED_ARITHMETIC'])
        .values('source_id','source__relative_path','source__document_stage_candidate','source__contract_codes_candidate')
        .annotate(count=Count('id')).order_by('-count'))
    complete_sources=set(NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').values_list('source_id',flat=True).distinct())
    partial_sources=set(NativeExcelPartialPriceEvidence.objects.values_list('source_id',flat=True).distinct())
    old_only=set(NativeExcelSource.objects.filter(skipped_existing_rows__gt=0).values_list('pk',flat=True))
    no_complete=set(NativeExcelSource.objects.values_list('pk',flat=True))-complete_sources
    return render(request,'workbench/native_excel_quality.html',{
      'nav':'native_excel_quality','groups':groups,'source_count':NativeExcelSource.objects.count(),
      'run_count':ExcelIntegrationRun.objects.filter(parser_version=VERSION).count(),
      'run_errors':ExcelIntegrationRun.objects.filter(parser_version=VERSION,status__in=['ERROR','RUNNING','PENDING']).count(),
      'source_relation_count':PriceEvidenceRelation.objects.filter(left_kind='FILE').count(),
      'amount_mismatches':sum(g['count'] for g in groups),
      'complete_sources':len(complete_sources),'partial_without_complete':len(partial_sources&no_complete),
      'needs_layout':len(no_complete-partial_sources-old_only),
      'partial_total':NativeExcelPartialPriceEvidence.objects.exclude(id__in=PriceEvidenceRelation.objects.filter(left_kind='PARTIAL',relation='EXACT_DUPLICATE').values('left_key')).count(),
      'complete_total':NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').count(),
      'excluded_count':NativeExcelPriceResolution.objects.filter(disposition='COST_ANALYSIS_NOT_BOQ').count(),
      'corrected_count':NativeExcelPriceResolution.objects.filter(disposition='COLUMN_ALIGNED_ARITHMETIC').count()})

import uuid
from collections import Counter
from decimal import Decimal
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods, require_GET
from django.core.exceptions import ValidationError, PermissionDenied, ObjectDoesNotExist
from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse
from backend.core.models import CostAnalysisReport, SettlementIndicatorCandidate, NativeExcelSource, PricePublication, BusinessAction
from backend.ingestion.storage import IngestionError
from backend.analysis import services, quotation, indicators
from backend.settlement import services as settlement
from .unified_price_views import pdf_scope, workbook_bytes

EXPECTED=(ValidationError,ValueError,TypeError,KeyError,IngestionError,ObjectDoesNotExist)

def issue(exc):return '；'.join(exc.messages) if isinstance(exc,ValidationError) else str(exc)

@login_required
@require_http_methods(['GET','POST'])
def reference(request):
    services.authorize(request.user);error=None
    if request.method=='POST':
        try:
            filters={k:request.POST.get(k,'') for k in ('query','project','building','year_from','year_to','unit','stage','category','override_filters')}
            report=services.analyze(request.user,request.POST.get('requirement',''),filters,pdf_scope(request),remote_authorized=request.POST.get('remote_authorized')=='yes')
            return redirect('workbench:analysis_report',report_id=report.pk)
        except EXPECTED as exc:error=issue(exc)
    reports=CostAnalysisReport.objects.filter(owner=request.user).order_by('-created_at')[:20]
    return render(request,'workbench/analysis/reference.html',{'issue':error,'reports':reports,'nav':'analysis','values':request.POST if request.method=='POST' else request.GET},status=400 if error else 200)

from backend.analysis.presentation import case_sections
from backend.ingestion.unified_prices import canonical_unit

@login_required
@require_GET
def report(request,report_id):
    from backend.analysis.local_intent import describe as describe_requirement
    value=get_object_or_404(CostAnalysisReport,pk=report_id,owner=request.user)
    try:services.checked_report(request.user,value,pdf_scope(request))
    except EXPECTED as exc:return render(request,'workbench/error.html',{'message':issue(exc)},status=409)
    if request.GET.get('export')=='xlsx':
        response=HttpResponse(services.report_workbook(value),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition']='attachment; filename="grounded-cost-analysis.xlsx"';return response
    from urllib.parse import urlencode
    change_url='/analysis/?'+urlencode({'requirement':value.requirement,**{k:v for k,v in value.payload['filters'].items() if isinstance(v,str)},'override_filters':'yes'})
    return render(request,'workbench/analysis/report.html',{'report':value,'p':value.payload,'change_url':change_url,'nav':'analysis',
        'facts':describe_requirement(value.requirement),'sections':case_sections(value.payload.get('rows',[]))})

@login_required
@require_http_methods(['GET','POST'])
def quote_assist(request,quote_id):
    services.authorize(request.user);error=None;rows=[]
    from backend.quotation.services import owned
    quote=owned(request.user,quote_id)
    if request.method=='POST':
        try:
            if request.POST.get('action')=='adopt':
                quotation.adopt(request.user,quote_id,line_id=request.POST['line_id'],selection=request.POST['selection'],
                    version=request.POST['version'],token=request.POST['token'],ack=request.POST.get('ack')=='yes',allowed_pdf=pdf_scope(request))
                return redirect('workbench:quote_detail',quote_id=quote_id)
            quote,rows=quotation.suggest(request.user,quote_id,pdf_scope(request))
        except EXPECTED as exc:error=issue(exc)
    if request.POST.get('action')=='export' and not error:
        data=[]
        for i,r in enumerate(rows,1):
            for m in r['matches'] or [{}]:data.append([i,r['data'].get('name'),r['data'].get('specification'),r['line'].quantity,
                r['data'].get('unit'),r['data'].get('unit_price'),'；'.join(r['flags']),m.get('item'),m.get('rate'),m.get('difference'),m.get('match_reason'),m.get('comparison_warning'),m.get('path'),m.get('sha')])
        response=HttpResponse(workbook_bytes(data,['原顺序','本次项目','特征','工程量','单位','本次单价','缺项','候选','参考单价','数值差','匹配依据','口径限制','原始路径','SHA256']),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition']='attachment; filename="quotation-reference-explanations.xlsx"';return response
    return render(request,'workbench/analysis/quote_assist.html',{'quote':quote,'rows':rows,'issue':error,'token':uuid.uuid4(),'nav':'quotations'},status=400 if error else 200)

@login_required
@require_GET
def analytics(request):
    services.authorize(request.user);rows=[];groups=[];error=None;facets=[];dimensions=[]
    try:
        filters={k:request.GET.get(k,'') for k in ('project','building','year_from','year_to','unit','stage','category','supplier','contract')}
        rows=services.pool(request.user,filters,pdf_scope(request))
        if request.GET.get('q'):
            q=request.GET['q'].casefold()[:150];rows=[r for r in rows if q in (r['item']+' '+r['spec']).casefold()]
        # Every observation is retained; no combining m² and item or quote and settlement.
        counts=Counter((r['year'] or '年份未知',r['building_value'] or '楼栋未知',r['stage'],r['unit_value'],r['data_type']) for r in rows)
        facets=[{'year':k[0],'building':k[1],'stage':k[2],'unit':k[3],'type':k[4],'count':v} for k,v in sorted(counts.items(),key=lambda kv:tuple(str(x) for x in kv[0]))]
        groups=sorted(services.group_prices(rows),key=lambda g:(-g['count'],str(g['item'] or '')))
        for label,key,default in (('按年份','year','年份未知'),('按楼栋','building_value','楼栋未知'),('按价格阶段','stage','阶段未知'),('按计量单位','unit_value','未载单位')):
            norm=canonical_unit if key=='unit_value' else (lambda v:v)
            top=Counter((norm(r[key]) if r[key] not in (None,'','UNKNOWN','unknown') else default) for r in rows).most_common(8)
            peak=top[0][1] if top else 1
            dimensions.append({'label':label,'items':[{'name':n,'count':c,'w':round(c*10/peak)} for n,c in top]})
    except EXPECTED as exc:error=issue(exc)
    confirmed=indicators.accessible(request.user,confirmed_only=True) if request.user.has_perm('core.view_business_settlement') else []
    filtered=any(request.GET.get(k) for k in ('q','project','building','year_from','year_to','unit','stage','category','supplier','contract'))
    return render(request,'workbench/analysis/analytics.html',{'rows':rows[:100],'count':len(rows),'groups':groups[:100],'group_count':len(groups),
        'comparable':sum(1 for g in groups if g['count']>=3),'dimensions':dimensions,'filtered':filtered,
        'facets':facets[:100],'trends':services.price_trends(rows),'confirmed':confirmed,'filters':request.GET,'issue':error,'nav':'indicators'})

@login_required
@require_http_methods(['GET','POST'])
def indicator_prepare(request,draft_id):
    draft=get_object_or_404(settlement.authorized_drafts(request.user),pk=draft_id);error=None
    if request.method=='POST':
        try:
            if request.POST.get('checked')!='yes':raise ValidationError('请确认分子、分母及证据')
            fields={k:request.POST.get(k,'') for k in ('denominator','unit','denominator_evidence_id','scope','category','building','project_type','reason')}
            candidate=indicators.prepare(request.user,draft.pk,**fields)
            return redirect('workbench:indicator_detail',candidate_id=candidate.pk)
        except EXPECTED as exc:error=issue(exc)
    return render(request,'workbench/analysis/indicator_prepare.html',{'draft':draft,'issue':error,'nav':'indicators'},status=400 if error else 200)

@login_required
@require_http_methods(['GET','POST'])
def indicator_detail(request,candidate_id):
    value=get_object_or_404(SettlementIndicatorCandidate,pk=candidate_id,settlement__in=settlement.authorized_drafts(request.user));error=None
    try:indicators.validate_candidate(request.user,value)
    except EXPECTED as exc:error=issue(exc)
    if request.method=='POST' and not error:
        try:
            if request.POST.get('checked')!='yes':raise ValidationError('请确认已经独立核对原结算、计量分母及适用范围')
            indicators.decide(request.user,value.pk,action=request.POST.get('action'),scope=request.POST.get('scope',''),reason=request.POST.get('reason',''),token=request.POST.get('token'))
            return redirect(request.path)
        except EXPECTED as exc:error=issue(exc)
    decisions=value.indicatorapplicabilitydecision_set.select_related('actor').order_by('created_at')
    return render(request,'workbench/analysis/indicator_detail.html',{'candidate':value,'p':value.payload,'events':decisions,'issue':error,'token':uuid.uuid4(),'nav':'indicators'},status=400 if error else 200)

@login_required
@require_GET
def dashboard(request):
    services.authorize(request.user)
    from backend.core.models import NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence, ContractPriceSubmission
    from backend.quotation.models import QuoteDraft
    from backend.suppliers.models import BusinessMasterCandidate
    workstates=Counter();settlementstates=Counter()
    for draft in settlement.authorized_drafts(request.user):
        if draft.snapshot.get('simulated_business'):continue
        settlementstates[settlement.state('settlement',draft.pk)]+=1
    # Use original scoped querysets for business totals; candidates are never formal masters.
    from .business_views import contract_queryset,work_queryset
    contracts=contract_queryset(request.user) if request.user.has_perm('core.view_business_settlement') else []
    if request.user.has_perm('core.view_business_settlement'):
        for work in work_queryset(request.user):
            if not work.source_snapshot.get('simulated_business'):workstates[settlement.state('work_order',work.pk)]+=1
    stats={'原生Excel文件':NativeExcelSource.objects.count(),'完整价格候选':NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').count(),
        '独立单价及缺字段证据':NativeExcelPartialPriceEvidence.objects.count(),'我的报价草稿':QuoteDraft.objects.filter(owner=request.user).count()}
    from backend.pricing.contract_release import confirmed_native_prices
    stats['当前可用正式原生价格']=confirmed_native_prices(request.user,limit=0,include_simulation=False)['matched_count']
    from backend.quotation import services as quotes
    quote_total=Decimal(0);quote_pending=0
    for quote in QuoteDraft.objects.filter(owner=request.user):
        totals=quotes.pricing_summary(quote)
        if totals['ready']:quote_total+=Decimal(totals['total'])
        else:quote_pending+=1
    stats['我的费用完整报价合计（草稿元）']=format(quote_total,'.2f')
    stats['费用或清单待完善报价']=quote_pending
    if request.user.has_perm('suppliers.view_supplier'):
        from backend.suppliers.models import SupplierContract
        from backend.suppliers.services import scoped_suppliers
        ledgers=SupplierContract.objects.filter(record_state='verified',supplier__in=scoped_suppliers(request.user))
        stats['已确认主合同']=ledgers.count()
        stats['已确认合同涉及供应商']=ledgers.values('supplier_id').distinct().count()
        stats['已确认合同涉及项目']=ledgers.values('project_id').distinct().count()
    return render(request,'workbench/analysis/dashboard.html',{'stats':stats,'workstates':dict(workstates),'settlementstates':dict(settlementstates),
        'contract_count':len(contracts),'candidates':BusinessMasterCandidate.objects.count() if request.user.has_perm('suppliers.view_businessmastercandidate') else None,'nav':'home'})

"""Original employee home layout over fresh authorized business projections."""
from django.shortcuts import render
from django.core.exceptions import PermissionDenied,ValidationError
from backend.core.models import (PricePublication,
    ContractPriceSubmission,WorkOrder,SettlementDraft)
from backend.suppliers.models import BusinessMasterCandidate,BusinessMasterDecision
from . import document_access as access, home_data as data
from .document_business import allowed_contracts


def home(request):
    from .document_quote import check_quote
    from backend.analysis.services import checked_report
    from .unified_price_views import pdf_scope
    actor=request.user
    policy=access.Policy(actor)
    copies=list(policy.occurrences('copy'))
    identities={(access.canonical_path(o.original_path),o.asset.sha256) for o in copies}
    visible_ids={o.pk for o in copies}
    contracts=allowed_contracts(actor)
    contract_ids=set(contracts.values_list('pk',flat=True))
    publications=list(PricePublication.objects.filter(price__primary_evidence__occurrence_id__in=visible_ids,price__line__contract_id__in=contract_ids))
    pending=0
    decided=BusinessMasterDecision.objects.filter(outcome='confirmed').values('candidate_id')
    for item in BusinessMasterCandidate.objects.filter(kind='contract').exclude(pk__in=decided):
        sources=item.payload.get('sources') or []
        if sources and all((access.canonical_path(s.get('path','')),s.get('sha256')) in identities for s in sources):pending+=1
    quotes=[]
    for row in data.recent_quotes(actor,limit=30):
        try:check_quote(actor,row['quote'].pk)
        except PermissionDenied:continue
        quotes.append(row)
        if len(quotes)==5:break
    reports=[]
    for report in data.recent_reports(actor,limit=30):
        try:checked_report(actor,report,pdf_scope(request))
        except (PermissionDenied,ValidationError,KeyError,TypeError,ValueError):continue
        reports.append(report)
        if len(reports)==5:break
    show_sim=request.GET.get('sim')=='1'
    todos=[]
    kinds={'workbench:business_price_batch':(ContractPriceSubmission,'contract_id'),
        'workbench:business_work':(WorkOrder,'agreement_id'),
        'workbench:business_settlement':(SettlementDraft,'work_order__agreement_id')}
    for todo in data.my_todos(actor,include_simulated=show_sim,limit=100):
        model,field=kinds[todo['url_name']]
        if model.objects.filter(pk=todo['arg'],**{field+'__in':contract_ids}).exists():todos.append(todo)
    works=WorkOrder.objects.filter(agreement_id__in=contract_ids)
    drafts=SettlementDraft.objects.filter(work_order__agreement_id__in=contract_ids)
    sim={'works':sum(data.is_simulated_work(w) for w in works),
         'drafts':sum(data.is_simulated_draft(d) for d in drafts),
         'contracts':sum(data.is_simulated_contract(c) for c in contracts)}
    sim['total']=sum(sim.values())
    from backend.core.models import NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,ExcelPriceIntake,MachinePriceIntake
    native,partial,_,_=access.filter_price_sources(NativeExcelPriceCandidate.objects.all(),NativeExcelPartialPriceEvidence.objects.all(),ExcelPriceIntake.objects.all(),MachinePriceIntake.objects.all(),actor)
    status={'history_rows':native.count()+partial.count(),
        'published':sum(not p.approved_scope.get('simulation_only') for p in publications),
        'simulated_published':sum(bool(p.approved_scope.get('simulation_only')) for p in publications),'pending_packages':pending}
    return render(request,'workbench/home.html',{'nav':'home','quotes':quotes,'reports':reports,
        'authorized_total':policy.occurrences('search').count(),'todos':todos[:6],'reviewer_first':data.is_reviewer(actor),
        'status':status,'sim':sim,'show_sim':show_sim,'scoped_home':True,
        'can_price':actor.has_perm('core.view_nativeexcelpricecandidate'),
        'can_framework':actor.has_perm('core.view_business_settlement'),
        'can_status':actor.has_perm('core.view_nativeexcelpricecandidate') or actor.has_perm('core.view_business_settlement')})

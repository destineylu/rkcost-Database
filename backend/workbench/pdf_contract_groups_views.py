"""Staff or source-scoped, read-only PDF-to-contract grouping suggestions."""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_GET
from .machine_catalog_views import scoped_sources,readonly

@require_GET
@login_required(login_url='/login/')
def index(request):
    allowed=scoped_sources(request)
    db=readonly()
    try:
        params=[]
        where=''
        if allowed is not None:
            if not allowed:raise Http404
            where=' WHERE source_sha256 IN ('+','.join('?' for _ in allowed)+')'
            params=sorted(allowed)
        query='''SELECT group_key,group_basis,max(exact_business_number) AS contract_code,
                     count(*) AS pdf_count,
                     sum(CASE WHEN contract_version_candidate_id IS NOT NULL THEN 1 ELSE 0 END) AS exact_matches
                   FROM pdf_contract_group_candidates'''+where+''' GROUP BY group_key,group_basis
                   ORDER BY pdf_count DESC,group_key'''
        groups=[dict(row) for row in db.execute(query,params)]
        page=Paginator(groups,30).get_page(request.GET.get('page'))
        source_count=sum(x['pdf_count'] for x in groups)
    finally:db.close()
    return render(request,'workbench/pdf_contract_groups.html',{'groups':page,'total_groups':len(groups),
        'scope_sources':source_count,'nav':'machine_catalog'})

@require_GET
@login_required(login_url='/login/')
def detail(request,group_key):
    allowed=scoped_sources(request)
    db=readonly()
    try:
        query='SELECT source_sha256,source_id,original_path,exact_business_number,contract_version_candidate_id,group_basis FROM pdf_contract_group_candidates WHERE group_key=?'
        params=[group_key]
        if allowed is not None:
            query+=' AND source_sha256 IN ('+','.join('?' for _ in allowed)+')'
            params+=sorted(allowed)
        records=[dict(row) for row in db.execute(query+' ORDER BY source_id,source_sha256',params)]
    finally:db.close()
    if not records:raise Http404
    import uuid
    from backend.core.models import ContractVersion,SourceOccurrence,SourceGrant
    from backend.catalog.authority import readable
    candidates=[]
    if group_key.startswith('CODE:') and request.user.has_perm('core.add_catalogchange'):
        for version in ContractVersion.objects.select_related('cluster').filter(business_number__isnull=False):
            if version.business_number.upper().replace('_','-').replace(' ','-')==group_key[5:] and readable(request.user,version):
                candidates.append(version)
    granted_shas=set(SourceGrant.objects.filter(user=request.user,can_review=True,revoked_at__isnull=True,
         occurrence__registry_namespace='pdf-price-corpus-source-v1').values_list('occurrence__asset__sha256',flat=True))
    for row in records:
        row['can_propose_source']=row['source_sha256'] in granted_shas
    return render(request,'workbench/pdf_contract_group_detail.html',{'records':records,
        'group_key':group_key,'matching_contracts':candidates,
        'can_propose':bool(candidates), 'proposal_key':str(uuid.uuid4()),
        'nav':'machine_catalog'})

from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import permission_required
from django.contrib import messages
from django.shortcuts import redirect
from django.core.exceptions import PermissionDenied
from backend.core.models import ContractVersion,SourceGrant,SourceOccurrence,Evidence
from backend.catalog.authority import readable
from backend.catalog.linking import propose_links,current_link
from backend.ingestion.storage import IngestionError
from .machine_catalog_views import controlled_source_pdf
import uuid

@require_POST
@login_required(login_url='/login/')
@permission_required('core.add_catalogchange',raise_exception=True)
def propose_group(request,group_key):
    """One explicit atomic candidate association for selected inspected PDF originals.

    Never creates confirmed associations or contract/price approvals.
    """
    allowed=scoped_sources(request)
    if not group_key.startswith('CODE:'):
        raise Http404('Only unequivocal source-path code groups can be batch proposed')
    chosen=request.POST.getlist('source_sha256')
    if not (1<=len(chosen)<=100) or len(chosen)!=len(set(chosen)):
        return render(request,'workbench/error.html',{'message':'请选择1至100份不同的PDF来源。'},status=400)
    if allowed is not None and not set(chosen)<=allowed:
        raise Http404
    if request.POST.get('inspected_all')!='yes':
        return render(request,'workbench/error.html',{'message':'必须由本人实际查看并确认每份选中PDF的合同归属。'},status=400)
    reason=request.POST.get('reason','').strip()
    if not 24<=len(reason)<=3000:
        return render(request,'workbench/error.html',{'message':'需说明各PDF与合同关联的真实依据和未知事项。'},status=400)
    relation=request.POST.get('relation_kind')
    if relation not in ('boq_detail','quote_attachment','pricing_explanation','summary_attachment','unclassified'):
        return render(request,'workbench/error.html',{'message':'请选择有效的资料角色。'},status=400)
    try:
        contract_id=uuid.UUID(request.POST.get('contract_id',''))
        request_id=uuid.UUID(request.POST.get('idempotency_key',''))
    except (TypeError,ValueError,AttributeError):
        return render(request,'workbench/error.html',{'message':'合同与提交编号格式无效。'},status=400)
    contract=ContractVersion.objects.select_related('cluster').filter(pk=contract_id).first()
    if not contract or not readable(request.user,contract) or not contract.business_number:
        raise Http404
    actual_code=contract.business_number.upper().replace('_','-').replace(' ','-')
    if actual_code!=group_key[5:]:
        return render(request,'workbench/error.html',{'message':'合同业务编号与此PDF来源组的合同编号不一致，不允许批量归属。'},status=409)
    db=readonly()
    try:
        markers=','.join('?' for _ in chosen)
        entries=[dict(r) for r in db.execute(
            'SELECT source_sha256 FROM pdf_contract_group_candidates WHERE group_key=? AND source_sha256 IN ('+markers+')',
            [group_key]+chosen)]
    finally:db.close()
    if len(entries)!=len(chosen):raise Http404
    source_by_sha={o.asset.sha256:o for o in SourceOccurrence.objects.filter(
        registry_namespace='pdf-price-corpus-source-v1',asset__sha256__in=chosen).select_related('asset')}
    if len(source_by_sha)!=len(chosen):raise Http404
    ids=[o.id for o in source_by_sha.values()]
    grants=set(SourceGrant.objects.filter(user=request.user,can_review=True,revoked_at__isnull=True,
                      occurrence_id__in=ids).values_list('occurrence_id',flat=True))
    if grants!=set(ids):raise PermissionDenied('Missing individual Registry source grants')
    proposals=[]
    for sha in sorted(chosen):
        source=source_by_sha[sha]
        evidence=Evidence.objects.filter(occurrence=source,key='whole-original',extraction_version='T06-registration-v1').first()
        if evidence is None:raise Http404
        previous=current_link(source.pk)
        if previous and (previous.state=='confirmed' or previous.change.operation!='propose'):
            return render(request,'workbench/error.html',{'message':'存在已确认或人工修订的合同归属，必须使用专业关联变更流程。'},status=409)
        original=controlled_source_pdf(request,sha);original.close()
        proposals.append(dict(occurrence_id=str(source.pk),
            expected_revision_id=str(previous.pk) if previous else None,
            cluster_id=str(contract.cluster_id),contract_id=str(contract.pk),
            relation_kind=relation,state='candidate',evidence_ids=[str(evidence.pk)],
            reasoning=dict(method='BATCH_EXPLICIT_PDF_REVIEW',
                source_path_exact_code=group_key[5:],reviewed_original_pdf=True,
                human_reason=reason,limitations='CANDIDATE_ONLY_NO_PRICE_OR_AUTHORITY_APPROVAL')))
    try:
        propose_links(entries=proposals,actor=request.user,reason=reason,idempotency_key=request_id)
    except (IngestionError,ValueError) as e:
        return render(request,'workbench/error.html',{'message':'本组PDF候选合同归属未保存：'+str(e)},status=409)
    messages.success(request,f'已保存{len(proposals)}份PDF的候选合同归属（尚未确认合同及单价）。')
    return redirect('workbench:pdf_contract_group_detail',group_key=group_key)

"""Explicit operator proposal of PDF-to-contract association. Never confirms contract or price."""
import uuid
from django.contrib.auth.decorators import login_required,permission_required
from django.conf import settings
from django.http import Http404
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.shortcuts import render,redirect
from django.views.decorators.http import require_POST
from backend.core.models import ContractVersion,SourceOccurrence,Evidence
from backend.catalog.authority import readable
from backend.catalog.linking import current_link,propose_links
from backend.ingestion.storage import IngestionError
from .machine_catalog_views import scoped_sources,controlled_source_pdf

ALLOWED_ROLES={'boq_detail','quote_attachment','pricing_explanation','summary_attachment','unclassified'}

@require_POST
@login_required(login_url='/login/')
@permission_required('core.add_catalogchange',raise_exception=True)
def propose(request,sha):
    if settings.WORKBENCH_MODE!='registry':raise Http404
    allowed=scoped_sources(request)
    if allowed is not None and sha not in allowed:raise Http404
    try:
        contract_id=uuid.UUID(request.POST.get('contract_id',''))
    except (ValueError,TypeError,AttributeError):
        return render(request,'workbench/error.html',{'message':'请从已有合同版本中选择真实合同。'},status=400)
    contract=ContractVersion.objects.select_related('cluster').filter(pk=contract_id).first()
    if not contract or not readable(request.user,contract):raise Http404('Unavailable contract')
    relation=request.POST.get('relation_kind','')
    reason=request.POST.get('reason','').strip()
    if relation not in ALLOWED_ROLES or not 20<=len(reason)<=2000 or request.POST.get('inspected_source')!='yes':
        return render(request,'workbench/error.html',{'message':'需要原件核对、资料类别以及具体归属理由；不能凭机器文件名直接确认。'},status=400)
    source=SourceOccurrence.objects.select_related('asset').filter(
        registry_namespace='pdf-price-corpus-source-v1',asset__sha256=sha).first()
    if not source or source.asset.verified_sha256!=sha:raise Http404
    proof=Evidence.objects.filter(occurrence=source,key='whole-original',extraction_version='T06-registration-v1').first()
    if not proof:raise Http404
    existing=current_link(source.pk)
    # Existing confirmed or manually amended links must be handled in the dedicated link management flow.
    if existing and (existing.state=='confirmed' or existing.change.operation!='propose'):
        return render(request,'workbench/error.html',{'message':'现有确认/人工修订关联不得被候选提议覆盖。'},status=409)
    checked=controlled_source_pdf(request,sha);checked.close()
    try:
        token=str(uuid.UUID(request.POST.get('idempotency_key','')))
        entries=[dict(occurrence_id=str(source.pk),
              expected_revision_id=str(existing.pk) if existing else None,
              cluster_id=str(contract.cluster_id),contract_id=str(contract.pk),
              relation_kind=relation,state='candidate',
              evidence_ids=[str(proof.pk)],
              reasoning={'method':'EXPLICIT_HUMAN_PDF_CONTRACT_ASSOCIATION_PROPOSAL',
                    'reviewed_original_pdf':True,'source_sha256':sha,
                    'limitations':'CANDIDATE_LINK_NOT_CONFIRMED_CONTRACT_OR_PRICE',
                    'reviewer_reason':reason})]
        change=propose_links(entries=entries,actor=request.user,reason=reason,idempotency_key=token)
    except (ValueError,IngestionError) as error:
        return render(request,'workbench/error.html',{'message':'合同归属候选未写入：'+str(error)},status=409)
    messages.success(request,'已保存受控PDF来源与合同包的候选归属，尚未确认归属、合同适用性或任何价格。')
    return redirect('workbench:pdf_release_readiness')

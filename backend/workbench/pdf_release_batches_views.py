"""Read-only batch-release dashboard plus explicit authorized batch publication POST."""
import uuid
import re
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Count,Q
from django.http import Http404
from django.core.paginator import Paginator
from django.core.exceptions import PermissionDenied
from django.shortcuts import render,redirect
from django.views.decorators.http import require_http_methods,require_GET
from backend.core.models import MachinePriceReleaseBatch,MachinePriceIntake,ContractVersion,PricePublication,DocumentLinkRevision,MachinePriceSourcePlacement
from backend.catalog.authority import readable
from .machine_catalog_views import scoped_sources
from .pdf_bulk_release import frozen_members,release,MAX_ROWS
from .pdf_price_business_signoffs import load as business_signoffs,DB as BUSINESS_REVIEW_DB

@require_GET
@login_required(login_url='/login/')
def index(request):
    allowed=scoped_sources(request)
    sources=MachinePriceIntake.objects.all()
    if allowed is not None:sources=sources.filter(source_sha256__in=allowed)
    summary={r['group_key']:r for r in sources.values('group_key').annotate(
        candidate_count=Count('id'),source_count=Count('source_sha256',distinct=True),
        priority_count=Count('id',filter=Q(preliminary_preflight='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT')))}
    # Only render batches containing at least one permitted source.
    packages=[{'batch_id':str(batch.pk),'group_key':batch.group_key,**summary[batch.group_key]}
              for batch in MachinePriceReleaseBatch.objects.order_by('group_key')
              if batch.group_key in summary]
    page=Paginator(packages,30).get_page(request.GET.get('page'))
    return render(request,'workbench/pdf_release_batches.html',
        {'nav':'release_batches','packages':page,'visible_groups':len(packages),
         'visible_price_rows':sum(x['candidate_count'] for x in summary.values())})

@require_http_methods(['GET','POST'])
@login_required(login_url='/login/')
def detail(request,batch_id):
    allowed=scoped_sources(request)
    batch=MachinePriceReleaseBatch.objects.filter(pk=batch_id).first()
    if not batch:raise Http404
    rows=MachinePriceIntake.objects.filter(group_key=batch.group_key)
    if allowed is not None:rows=rows.filter(source_sha256__in=allowed)
    if not rows.exists():raise Http404
    if request.method=='POST':
        if not request.user.has_perm('core.publish_price') or request.user.username.startswith('system-'):
            raise PermissionDenied('Named formal price publisher required')
        if request.POST.get('explicit_approval')!='yes':
            return render(request,'workbench/error.html',{'message':'必须由本人确认整批正式发布'},status=400)
        checked=request.POST.getlist('intake_id')
        try:
            result=release(user=request.user,batch_id=batch.pk,selected_ids=checked,
                contract_id=request.POST.get('contract_id'),
                use_scope=request.POST.get('approved_use_scope',''),
                reason=request.POST.get('reason',''),
                request_key=request.POST.get('idempotency_key'))
        except (ValueError,PermissionDenied) as exc:
            return render(request,'workbench/error.html',{'message':'整个批次未发布：'+str(exc)},status=409)
        messages.success(request,'正式发布成功：'+str(result['released_rows'])+'条；同批已在事务内全部完成。')
        return redirect('workbench:pdf_release_batch_detail',batch_id=batch.pk)
    # Validate immutable manifest before showing actionable approval affordances.
    frozen_members(batch)
    total=rows.count()
    is_publisher=(request.user.has_perm('core.publish_price') and not request.user.username.startswith('system-'))
    matching_versions=[]
    confirmed=[]
    if batch.group_key.startswith('CODE:'):
        for contract in ContractVersion.objects.filter(business_number__isnull=False).order_by('-version'):
            code=(contract.business_number or '').upper().replace('_','-').replace(' ','-')
            if code==batch.group_key[5:]:
                if readable(request.user,contract):matching_versions.append(contract)
                if contract.authority_state=='confirmed' and contract.applicability_confirmed and readable(request.user,contract):
                    confirmed.append(contract)
    source_ids=set(rows.values_list('occurrence_id',flat=True))
    confirmed_source_ids=set(DocumentLinkRevision.objects.filter(occurrence_id__in=source_ids,
        state='confirmed',next_revision__isnull=True).values_list('occurrence_id',flat=True))
    # Preserve original PDF physical source and numeric OCR line order.
    # Lexicographical record_id ordering is incorrect (r1, r10, ... r2),
    # and merging two near-identical PDFs hides the A/C building boundary.
    candidate_rows=list(rows.order_by('source_id','page','source_record_id')[:500])
    placements={p.intake_id:p for p in MachinePriceSourcePlacement.objects.filter(intake_id__in=[r.pk for r in candidate_rows])}
    line_pattern=re.compile(r'-p(?P<page>\d+)-OCR-t(?P<table>\d+)-r(?P<line>\d+)-g(?P<group>\d+)$')
    def source_position(item):
        match=line_pattern.search(item.source_record_id)
        return (int(match.group('table')),int(match.group('line')),
                int(match.group('group'))) if match else (99999,99999,99999)
    candidate_rows.sort(key=lambda item:(item.source_id,item.page,
                    placements[item.pk].printed_machine_row_number if item.pk in placements else source_position(item)[1],
                    item.source_record_id))
    existing=set(PricePublication.objects.filter(price__input_key__in=[
       'PDF:'+r.source_kind+':'+r.source_record_id for r in candidate_rows
    ]).values_list('price__input_key',flat=True))
    is_pilot=batch.group_key=='CODE:RK-F-GC-2025-077'
    if is_pilot and (len(candidate_rows)!=66 or len(placements)!=66):
        raise RuntimeError('F1759/F3057 source-building layout is missing required frozen entries')
    source_title={'F1759':'合同PDF附件','F3057':'独立报价单PDF'}
    display_sources=[]
    source_group=None
    # The A/C section boundary is anchored to the original F1759/F3057
    # printed quotation (A section lines 1–16; C starts source line 17).
    # This is display/evidence metadata only, not an approved business price.
    for item in candidate_rows:
        item.is_formally_published='PDF:'+item.source_kind+':'+item.source_record_id in existing
        item.is_dual_business_signed=(BUSINESS_REVIEW_DB.exists() and
            set(business_signoffs(item.source_kind,item.source_record_id))=={'first','second'})
        placement=placements.get(item.pk)
        _,parsed_printed,_=source_position(item)
        item.source_printed_row_no=(placement.printed_machine_row_number if placement else
                                    parsed_printed if parsed_printed!=99999 else None)
        item.building_label=placement.building_label if placement else None
        item.section_line_no=placement.building_sequence_number if placement else None
        source_key=(item.source_id,item.source_sha256)
        if source_group is None or source_group['key']!=source_key:
            source_group={'key':source_key,'source_id':item.source_id,'page_first':item.page,
                          'label':source_title.get(item.source_id,'受控PDF来源'),
                          'sections':[]}
            display_sources.append(source_group)
        section_key=(item.page,item.building_label or '未单独确认楼栋')
        if not source_group['sections'] or source_group['sections'][-1]['key']!=section_key:
            source_group['sections'].append({'key':section_key,'label':section_key[1],
                                             'page':item.page,'items':[],'possible_gaps':[]})
        source_group['sections'][-1]['items'].append(item)
    for source in display_sources:
        for section in source['sections']:
            seq=[x.section_line_no for x in section['items'] if x.section_line_no is not None]
            if seq:
                # Possible missing OCR lines (a missing index could be a heading,
                # subtotal or an unrecovered row; never assert a specific lost price).
                section['possible_gaps']=[n for n in range(min(seq),max(seq)+1) if n not in seq]
    complete=rows.filter(preliminary_preflight='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT').count()
    return render(request,'workbench/pdf_release_batch_detail.html',{
        'nav':'release_batches','batch':batch,'rows':candidate_rows,'display_sources':display_sources,'is_pilot':is_pilot,
        'visible_rows':total,'eligible_machine_preflight_only':complete,
        'can_publish':is_publisher and bool(confirmed),
        'confirmed_contracts':confirmed,'matching_contract_versions':matching_versions,
        'publisher_permission':is_publisher,'controlled_source_count':len(source_ids),
        'confirmed_source_count':len(confirmed_source_ids),
        'idempotency_key':str(uuid.uuid4()),'batch_max':MAX_ROWS,
        'limit_message':total>200})

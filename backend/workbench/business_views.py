"""Business adapters; original price, quotation and supplier services remain authoritative."""
from backend.ingestion.source_paths import local_original
import json,uuid,hashlib,logging
from pathlib import Path
from decimal import Decimal,InvalidOperation
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.contrib import messages
from django.core.exceptions import ValidationError,PermissionDenied,ObjectDoesNotExist
from django.core.paginator import Paginator
from django.db import OperationalError,transaction
from django.http import Http404,HttpResponse,FileResponse
from django.shortcuts import render,redirect,get_object_or_404
from django.views.decorators.http import require_GET,require_http_methods
from backend.core.models import (ContractVersion,ContractPriceSubmission,NativeExcelSource,NativeExcelPriceCandidate,PricePublication,
    RuleVersion,WorkOrder,SettlementDraft,SourceGrant,Evidence,BusinessAction,PriceEvidenceRelation)
from backend.suppliers.models import (BusinessMasterCandidate,BusinessMasterDecision,Supplier,SupplierProject,SupplierContract,SupplierQuoteSource)
from backend.suppliers import master_data
from backend.suppliers.services import scoped_suppliers,supplier_scope
from backend.pricing import contract_release as prices
from backend.settlement import services as settlement
from backend.ingestion.storage import IngestionError
from .business_forms import AuthorityForm,RuleForm,SubmissionForm

logger=logging.getLogger('backend.workbench.business')
EXPECTED=(ValidationError,ValueError,InvalidOperation,IngestionError,ObjectDoesNotExist,KeyError,TypeError,OperationalError)

@require_GET
def selection_javascript(request):
    return FileResponse((Path(__file__).parent/'static/workbench/business-selection.js').open('rb'),content_type='text/javascript')

ISSUE_CODES={'catalog_unavailable':'原件归属确认未完成：当前账号对相关原件的授权不足，或关联资料已变化。',
    'catalog_review_grants_required':'原件归属确认未完成：当前账号缺少相关原件的审核级授权。',
    'catalog_confirm_permission_required':'原件归属确认未完成：当前账号没有确认权限。',
    'catalog_exact_contract_required':'原件归属确认未完成：需要指定具体的协议版本。',
    'catalog_specific_source_proof_required':'原件归属确认未完成：需要指向原件中的具体位置。',
    'catalog_stale_revision':'原件归属已被他人更新，请重新打开页面后再试。',
    'catalog_manual_revision_preserved':'原件已有人工确认的归属，不能覆盖。',
    'catalog_invalid_request':'原件归属信息不完整，请重新打开页面后再试。',
    'catalog_idempotency_conflict':'本次操作与之前的提交冲突，请重新打开页面后再试。',
    'evidence_unavailable':'资料不存在或当前账号没有访问权限。','source_missing':'原件文件不存在，请核对后重试。',
    'source_fingerprint_mismatch':'原件内容与登记指纹不一致，已停止处理。','file_size_limit':'文件超过允许大小。',
    'unsupported_or_corrupt_format':'文件格式不支持或已损坏。','encrypted_archive':'文件已加密，无法读取。'}

def issue_text(exc):
    if isinstance(exc,OperationalError):
        trace=uuid.uuid4().hex[:8];logger.error('business operation failed trace=%s',trace,exc_info=exc)
        return f'系统正忙，本次操作未完成，请稍后重试。（错误编号 {trace}）'
    if isinstance(exc,ValidationError):return '；'.join(exc.messages)
    text=str(exc)
    if isinstance(exc,IngestionError):
        logger.warning('business operation refused code=%s',exc.code)
        if exc.code in ISSUE_CODES:return ISSUE_CODES[exc.code]
    elif any('\u4e00'<=ch<='\u9fff' for ch in text):return text
    trace=uuid.uuid4().hex[:8];logger.warning('business operation failed trace=%s type=%s detail=%s',trace,type(exc).__name__,text[:200])
    return f'本次操作未完成，请核对后重试；如仍失败请联系管理员。（错误编号 {trace}）'

def contract_queryset(actor):
    from . import document_access
    if document_access.enabled():
        from .document_business import allowed_contracts
        return allowed_contracts(actor)
    ids=SourceGrant.objects.filter(user=actor,revoked_at__isnull=True).values('occurrence_id')
    return ContractVersion.objects.filter(supplier_contract__supplier__in=scoped_suppliers(actor),primary_evidence__occurrence_id__in=ids).select_related('supplier_contract__supplier','primary_evidence','cluster')

@login_required
@require_GET
def master_index(request):
    master_data.require(request.user)
    from .pending_scope import candidates
    qs=candidates(request.user,action='export' if request.GET.get('export') else 'copy').order_by('kind','title');q=request.GET.get('q','')[:150];kind=request.GET.get('kind','')
    if q:qs=qs.filter(title__icontains=q)
    if kind in ('contract','supplier'):qs=qs.filter(kind=kind)
    page=Paginator(qs,35).get_page(request.GET.get('page'))
    rows=[{'candidate':c,'latest':master_data.latest(c)} for c in page]
    if request.GET.get('export')=='xlsx':
        request.document_export_checked=True
        from .unified_price_views import workbook_bytes
        data=workbook_bytes(([c.kind,c.title,c.snapshot_sha256,json.dumps(c.payload,ensure_ascii=False)] for c in qs),['候选类型','名称/合同包','原始快照SHA256','原始字段和证据（候选未确权）'])
        response=HttpResponse(data,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');response['Content-Disposition']='attachment; filename="business-master-candidates.xlsx"';return response
    return render(request,'workbench/business/master_index.html',{'rows':rows,'page':page,'q':q,'kind':kind,'counts':{'contracts':candidates(request.user).filter(kind='contract').count(),'suppliers':candidates(request.user).filter(kind='supplier').count(),'confirmed':BusinessMasterDecision.objects.filter(outcome='confirmed',candidate__in=candidates(request.user)).count()},'nav':'business_master'})

@login_required
@require_http_methods(['GET','POST'])
def master_detail(request,candidate_id):
    master_data.require(request.user);candidate=get_object_or_404(BusinessMasterCandidate,pk=candidate_id);issue=None
    if request.method=='POST':
        try:
            outcome=request.POST.get('outcome')
            if outcome=='confirmed' and request.POST.get('business_confirmed')!='yes':raise ValidationError('业务确认需要本人明确勾选授权核查声明')
            data={key:request.POST.get(key,'') for key in ['supplier_name','supplier_id','alias_confirmed','credit_code','record_kind','parent_contract_id','existing_contract_id','same_contract_confirmed','contract_number','title','project_name','project_id','signed_date','amount','evidence_reference','evidence_path']}
            master_data.decide(request.user,candidate.pk,outcome=outcome,data=data,reason=request.POST.get('reason',''),expected_decision=request.POST.get('expected_decision',''),idempotency_key=request.POST.get('request_key'))
            messages.success(request,'审核记录已保存；仅业务确认会进入原主数据台账，未批准任何价格。');return redirect('workbench:business_master_detail',candidate_id=candidate.pk)
        except EXPECTED as exc:issue=issue_text(exc)
    from .pending_scope import require_candidate,limited
    require_candidate(request.user,candidate)
    latest=master_data.latest(candidate);values=request.POST.dict() if issue else latest.data if latest else {}
    match_path=Path(__file__).resolve().parents[2]/'runtime/registry/business-phase/供应商名称候选匹配.json'
    matches=[m for m in json.loads(match_path.read_text(encoding='utf8')) if candidate.title in (m['left'],m['right'])] if candidate.kind=='supplier' and match_path.exists() else []
    return render(request,'workbench/business/master_detail.html',{'candidate':candidate,'latest':latest,'values':values,'supplier_name_initial':values.get('supplier_name') or candidate.payload.get('name',''),'issue':issue,'request_key':uuid.uuid4(),
        'suppliers':__import__('backend.workbench.business_scope',fromlist=['complete_suppliers']).complete_suppliers(request.user) if limited(request.user) else Supplier.objects.all(),'projects':SupplierProject.objects.filter(supplier_contracts__pk__in=__import__('backend.workbench.business_scope',fromlist=['ledger_ids']).ledger_ids(request.user)).distinct() if limited(request.user) else SupplierProject.objects.all(),'parent_contracts':SupplierContract.objects.filter(record_state='verified',pk__in=__import__('backend.workbench.business_scope',fromlist=['ledger_ids']).ledger_ids(request.user)) if limited(request.user) else SupplierContract.objects.filter(record_state='verified'),'matches':[] if limited(request.user) else matches,'decisions':candidate.decisions.select_related('actor').order_by('-created_at'),'nav':'business_master'},status=400 if issue else 200)

@login_required
@require_GET
def candidate_source(request,candidate_id,index):
    master_data.require(request.user);candidate=get_object_or_404(BusinessMasterCandidate,pk=candidate_id)
    try:source=candidate.payload['sources'][index]
    except (IndexError,KeyError):raise Http404
    path=local_original(source['path']);allowed=[Path(__file__).resolve().parents[2]/'融科/融科',Path(__file__).resolve().parents[2]/'融科/融科2025-2026合同成本',Path(settings.WORKBENCH_ROOT)]
    if not any(path.resolve().is_relative_to(root.resolve()) for root in allowed) or not path.is_file():raise Http404
    stream=path.open('rb')
    if hashlib.file_digest(stream,'sha256').hexdigest()!=source['sha256']:
        stream.close();raise Http404('原件内容哈希变化，停止读取')
    stream.seek(0);return FileResponse(stream,as_attachment=True,filename=path.name)

def ledger_files(ledger):
    decisions=BusinessMasterDecision.objects.filter(contract=ledger,outcome='confirmed').select_related('candidate')
    files={}
    for decision in decisions:
        for source in decision.candidate.payload.get('sources',[]):files[source['path']]=source
    for link in SupplierQuoteSource.objects.filter(contract=ledger,confirmation_state='confirmed'):
        if link.excel_source_id.startswith('NATIVE:'):
            source=NativeExcelSource.objects.get(pk=link.excel_source_id[7:]);path=str(Path(source.original_root)/source.relative_path)
            files[path]={'path':path,'sha256':source.source_sha256,'native_id':str(source.pk)}
    return list(files.values())

@login_required
@require_http_methods(['GET','POST'])
def authority_new(request):
    prices.actor_for(request.user,'core.confirm_contract_authority');issue=None
    ledger_id=request.POST.get('ledger') or request.GET.get('ledger')
    try:ledger=SupplierContract.objects.filter(pk=ledger_id).first() if ledger_id else None
    except ValidationError:raise Http404
    files=ledger_files(ledger) if ledger else []
    initial={'ledger':ledger,'name':ledger.title if ledger else ''}
    form=AuthorityForm(request.POST if request.method=='POST' else None,initial=initial,ledger=ledger,files=files)
    if request.method=='POST' and form.is_valid():
        try:
            d=form.cleaned_data;source=files[int(d['primary_file'])];kind=d['proof_kind'];position=d['proof_position']
            locator={'kind':'excel','worksheet':d['worksheet'],'cell_range':position} if kind=='excel' else {'kind':'pdf','page':int(position)} if kind=='pdf' else {'kind':'body','block':position}
            contract=prices.create_contract_authority(request.user,d['ledger'],d['source'],**{k:d[k] for k in ['name','scope','tax_basis','supply_mode','measurement_basis','framework','reason']},
                validity_from=d['validity_from'].isoformat(),validity_to=d['validity_to'].isoformat(),primary_path=source['path'],primary_sha=source['sha256'],primary_locator=locator,
                grant_user_ids=[u.pk for u in d['grant_users']],expected_version=d['expected_version'])
            messages.success(request,'合同适用性版本已确认，单价仍需独立双审及发布。');return redirect('workbench:business_contract',contract_id=contract.pk)
        except EXPECTED as exc:issue=issue_text(exc)
    return render(request,'workbench/business/authority_new.html',{'form':form,'issue':issue,'ledgers':SupplierContract.objects.filter(record_state='verified'),'nav':'business_contract'},status=400 if issue else 200)

@login_required
@require_GET
def framework_list(request):
    if not request.user.has_perm('core.view_business_settlement'):raise PermissionDenied('需要正式结算查询权限')
    from . import home_data
    show_sim=request.GET.get('sim')=='1'
    contracts=contract_queryset(request.user).filter(cluster__kind='framework').order_by('business_number','-version')
    summary=settlement.ledger_summary(request.user)
    from .framework_agreements import agreement_summary
    works=list(work_queryset(request.user).order_by('-created_at')[:200])
    drafts=list(settlement.authorized_drafts(request.user).select_related('work_order').order_by('-created_at')[:200])
    hidden=sum(1 for w in works if home_data.is_simulated_work(w))+sum(1 for d in drafts if home_data.is_simulated_draft(d))
    if not show_sim:
        works=[w for w in works if not home_data.is_simulated_work(w)]
        drafts=[d for d in drafts if not home_data.is_simulated_draft(d)]
    for d in drafts:d.current_state=settlement.state('settlement',d.pk)
    contract_list=list(contracts)
    hidden+=sum(1 for c in contract_list if home_data.is_simulated_contract(c))
    if not show_sim:contract_list=[c for c in contract_list if not home_data.is_simulated_contract(c)]
    for c in contract_list:c.price_status=home_data.contract_price_status(c)
    from . import document_access
    agreement_count=len(contract_list) if document_access.enabled() and not document_access.is_admin(request.user) else agreement_summary()
    stages={'agreements':agreement_count,'contracts':len(contract_list),'works':len(works),
            'drafts':len(drafts),'approved':len(summary['rows'])}
    next_step=home_data.framework_next_step(request.user,contract_list,works,drafts)
    return render(request,'workbench/business/framework_list.html',{'contracts':contract_list,'summary':summary,'stages':stages,
        'recent_works':works[:8],'recent_drafts':drafts[:8],'next_step':next_step,'hidden_sim':hidden,'show_sim':show_sim,'nav':'framework'})

@login_required
@require_GET
def contract_detail(request,contract_id):
    contract=get_object_or_404(contract_queryset(request.user),pk=contract_id)
    if not request.user.has_perm('core.view_business_settlement') and not request.user.has_perm('core.view_nativeexcelpricecandidate'):raise PermissionDenied
    links=SupplierQuoteSource.objects.filter(contract=contract.supplier_contract,confirmation_state='confirmed',excel_source_id__startswith='NATIVE:')
    sources=NativeExcelSource.objects.filter(pk__in=[l.excel_source_id[7:] for l in links])
    rules=[]
    for rule in RuleVersion.objects.filter(contract=contract).order_by('-version'):rules.append({'rule':rule,'status':settlement.state('rule',rule.pk)})
    works=WorkOrder.objects.filter(agreement=contract,source_snapshot__schema=settlement.WORK_SCHEMA).order_by('-created_at')
    return render(request,'workbench/business/contract_detail.html',{'contract':contract,'sources':sources,'rules':rules,
        'batches':ContractPriceSubmission.objects.filter(contract=contract).order_by('-created_at'),'publications':PricePublication.objects.filter(price__line__contract=contract).select_related('price'),
        'works':[{'work':w,'state':settlement.state('work_order',w.pk)} for w in works],'agreement_status':settlement.agreement_status(contract),'agreement_events':settlement.actions('agreement',contract.pk),'request_key':uuid.uuid4(),'nav':'framework'})

@login_required
@require_http_methods(['POST'])
def agreement_state(request,contract_id):
    contract=get_object_or_404(contract_queryset(request.user),pk=contract_id)
    try:
        if request.POST.get('checked')!='yes':raise ValidationError('协议状态变化须明确核对原件及业务影响')
        settlement.change_agreement_status(request.user,contract.pk,action=request.POST.get('action'),reason=request.POST.get('reason',''),expected_state=request.POST.get('expected_state'),idempotency_key=request.POST.get('request_key'))
        messages.success(request,'协议状态已追加留痕。原批准结算不覆盖；暂停或终止时阻止新的引用和办理。')
    except EXPECTED as exc:messages.error(request,issue_text(exc))
    return redirect('workbench:business_contract',contract_id=contract.pk)

@login_required
@require_http_methods(['GET','POST'])
def native_submission(request,contract_id,source_id):
    contract=get_object_or_404(contract_queryset(request.user),pk=contract_id);prices.actor_for(request.user,'core.add_pricedraftrevision');source=get_object_or_404(NativeExcelSource,pk=source_id);prices.check_contract(request.user,contract,source)
    mode=request.POST.get('source_kind','NATIVE') if request.method=='POST' else request.GET.get('source_kind','NATIVE')
    if mode not in ('NATIVE','FRAMEWORK_UNIT_RATE'):raise Http404
    unit_mode=mode=='FRAMEWORK_UNIT_RATE'
    from . import review_progress
    progress_scope=str(contract.pk)+':'+mode
    progress=review_progress.latest(request.user,source.pk,progress_scope,'selection')
    initial={**(progress.payload.get('fields',{}) if progress else {}),'request_key':uuid.uuid4(),'checked':False}
    issue=None;form=SubmissionForm(request.POST if request.method=='POST' else None,initial=initial)
    if request.method=='POST' and request.POST.get('action')!='save_progress' and form.is_valid():
        try:
            d=form.cleaned_data;batch=prices.submit_native(request.user,contract.pk,source.pk,member_ids=request.POST.getlist('member_ids'),source_kind=mode,stage=d['stage'],business_date=d['business_date'].isoformat(),reason=d['reason'],idempotency_key=d['request_key'],checked=d['checked'])
            return redirect('workbench:business_price_batch',batch_id=batch.pk)
        except EXPECTED as exc:issue=issue_text(exc)
    rows=[]
    published=set(PricePublication.objects.filter(price__line__contract=contract,price__source_snapshot__schema=prices.SCHEMA).values_list('price__source_snapshot__native_id',flat=True))
    from .review_queue import reserved_native_ids
    reserved=reserved_native_ids(contract,source)
    if unit_mode:
        prices.source_occurrence(request.user,contract,source)
        from backend.pricing import framework_unit_rates as units
        try:
            if contract.cluster.kind!='framework':raise ValidationError('单位价入口仅适用于框架协议')
            candidates=units.preview(source)
        except EXPECTED as exc:candidates=[];issue=issue or issue_text(exc)
    else:candidates=source.price_rows.select_related('technical_resolution').order_by('worksheet','source_row')
    for row in candidates:
        error=None
        try:values=units.values(row) if unit_mode else prices.source_values(row)
        except EXPECTED as exc:error=issue_text(exc);values=None
        if str(row.pk) in published:error='本协议版本该清单已发布，保留原批准记录'
        elif str(row.pk) in reserved:error='该清单已有在审批次，请回到原批次继续，避免重复提交'
        rows.append({'row':row,'values':values,'error':error})
    from backend.core.validation import canonical_digest
    basis=canonical_digest({'source_sha256':source.source_sha256,'contract':contract.snapshot,'mode':mode,
        'rows':[[str(r['row'].pk),getattr(r['row'],'row_fingerprint',''),r['error'],r['values']['rate'] if r['values'] else None] for r in rows]})
    clean={str(r['row'].pk) for r in rows if not r['error']}
    selected=set(request.POST.getlist('member_ids')) if request.method=='POST' else set(initial.get('member_ids',[]))
    if request.method=='POST' and request.POST.get('action')=='save_progress':
        try:
            if len(selected)>500 or not selected.issubset(clean):raise ValidationError('进度只能保存本来源中技术核验通过且未发布的行，每批最多500条')
            fields={k:request.POST.get(k,'') for k in ['stage','business_date','reason']}
            if len(fields['reason'])>4000 or len(fields['stage'])>60 or len(fields['business_date'])>30:raise ValidationError('进度字段过长')
            fields['member_ids']=sorted(selected)
            review_progress.save(request.user,source.pk,progress_scope,'selection',fields=fields,basis=basis,expected=request.POST.get('expected_progress'),token=request.POST.get('request_key'))
            messages.success(request,'核对进度已保存，重新登录后可继续；尚未提交审批。')
            return redirect(request.path+'?source_kind='+mode)
        except EXPECTED as exc:issue=issue_text(exc)
    stale=bool(progress and progress.payload.get('basis')!=basis)
    if stale:selected=set()
    for row in rows:row['selected']=str(row['row'].pk) in selected and not row['error']
    from .review_queue import technical_summary
    summary=None if unit_mode else technical_summary([r['row'] for r in rows])
    return render(request,'workbench/business/native_submission.html',{'contract':contract,'source':source,'rows':rows,'technical_summary':summary,
        'clean_rows':[r for r in rows if not r['error']],'exception_rows':[r for r in rows if r['error']],
        'progress':progress,'progress_stale':stale,'form':form,'issue':issue,'unit_mode':unit_mode,'source_kind':mode,'nav':'business_prices'},status=400 if issue else 200)

@login_required
@require_http_methods(['GET','POST'])
def price_batch(request,batch_id):
    batch=get_object_or_404(ContractPriceSubmission.objects.filter(contract__in=contract_queryset(request.user)),pk=batch_id);issue=None
    if not request.user.has_perm('core.view_nativeexcelpricecandidate'):raise PermissionDenied
    from . import review_progress
    progress=review_progress.latest(request.user,batch.pk,'batch','notes')
    if request.method=='POST':
        try:
            action=request.POST.get('action');data={'reason':request.POST.get('reason',''),'snapshot_hash':request.POST.get('snapshot_hash'),'idempotency_key':request.POST.get('request_key')}
            if request.POST.get('save_progress')=='yes':
                if not (request.user.has_perm('core.add_reviewdecision') or request.user.has_perm('core.publish_price')):raise PermissionDenied
                prices.checked_prices(batch,request.user)
                if len(data['reason'])>4000:raise ValidationError('备注超过4000字')
                review_progress.save(request.user,batch.pk,'batch','notes',fields={'reason':data['reason']},basis=batch.snapshot_sha256,
                    expected=request.POST.get('expected_progress'),token=data['idempotency_key'])
                messages.success(request,'本人核对备注已保存，尚未作出审核或发布决定。');return redirect(request.path)
            if request.POST.get('checked')!='yes':raise ValidationError('请明确核对本批次原件和业务字段后再操作')
            if action=='confirm':prices.confirm_native(request.user,batch.pk,use_scope=request.POST.get('use_scope',''),allow_settlement=request.POST.get('allow_settlement')=='yes',**data)
            elif action=='return':
                if len((data.get('reason') or '').strip())<8:raise ValidationError('退回原因请至少写 8 个字，说明需要提交人改什么')
                prices.review_native(request.user,batch.pk,slot='review_1',outcome=request.POST.get('outcome') or 'reject',**data)
            elif action in ('review_1','review_2'):prices.review_native(request.user,batch.pk,slot=action,outcome=request.POST.get('outcome'),**data)
            elif action=='publish':prices.publish_native(request.user,batch.pk,use_scope=request.POST.get('use_scope',''),allow_settlement=request.POST.get('allow_settlement')=='yes',**data)
            else:raise ValidationError('请选择有效操作')
            messages.success(request,'价格已确认发布。' if action=='confirm' else '本次业务操作已保存。');return redirect('workbench:business_price_batch',batch_id=batch.pk)
        except EXPECTED as exc:issue=issue_text(exc)
    rows=[]
    try:checked=prices.checked_prices(batch,request.user)
    except EXPECTED as exc:checked=[];issue=issue or issue_text(exc)
    for price in checked:
        reviews=list(price.reviews.select_related('reviewer').all());publication=PricePublication.objects.filter(price=price).first()
        first=next((r for r in reviews if r.slot=='review_1'),None)
        blind=bool(request.user.has_perm('core.add_reviewdecision') and first and first.reviewer_id!=request.user.pk and not any(r.slot=='review_2' for r in reviews) and not publication)
        rows.append({'price':price,'reviews':[] if blind else reviews,'blind':blind,'publication':publication})
    legacy=any(r['reviews'] or r['blind'] for r in rows if not r['publication'])
    return render(request,'workbench/business/price_batch.html',{'batch':batch,'rows':rows,'all_published':bool(rows) and all(r['publication'] for r in rows),'issue':issue,'request_key':uuid.uuid4(),'progress':progress,
        'is_submitter':batch.actor_id==request.user.pk,'legacy_reviews':legacy,
        'note_initial':request.POST.get('reason','') if issue else progress.payload.get('fields',{}).get('reason','') if progress else '', 'nav':'business_prices'},status=400 if issue else 200)

@login_required
@require_http_methods(['GET','POST'])
def rule_new(request,contract_id):
    contract=get_object_or_404(contract_queryset(request.user),pk=contract_id);prices.actor_for(request.user,'core.confirm_framework_terms');issue=None
    form=RuleForm(request.POST if request.method=='POST' else None,initial={'request_key':uuid.uuid4(),'evidence_id':contract.primary_evidence_id,'measurement_basis':contract.snapshot.get('measurement_basis',''),'scope':contract.snapshot.get('scope','')})
    if request.method=='POST' and form.is_valid():
        try:
            data=dict(form.cleaned_data);token=data.pop('request_key');settlement.propose_rule(request.user,contract.pk,idempotency_key=token,**data)
            messages.success(request,'规则提议已保存，须另一名有权限人员确认。');return redirect('workbench:business_contract',contract_id=contract.pk)
        except EXPECTED as exc:issue=issue_text(exc)
    return render(request,'workbench/business/rule_new.html',{'form':form,'contract':contract,'issue':issue,'nav':'framework'},status=400 if issue else 200)

@login_required
@require_http_methods(['GET','POST'])
def rule_detail(request,rule_id):
    rule=get_object_or_404(RuleVersion.objects.filter(contract__in=contract_queryset(request.user)),pk=rule_id);issue=None
    if request.method=='POST':
        try:
            if request.POST.get('checked')!='yes':raise ValidationError('请逐项核对原件规则并明确确认')
            settlement.approve_rule(request.user,rule.pk,reason=request.POST.get('reason',''),idempotency_key=request.POST.get('request_key'));return redirect('workbench:business_contract',contract_id=rule.contract_id)
        except EXPECTED as exc:issue=issue_text(exc)
    return render(request,'workbench/business/rule_detail.html',{'rule':rule,'status':settlement.state('rule',rule.pk),'issue':issue,'request_key':uuid.uuid4(),'nav':'framework'},status=400 if issue else 200)

def work_queryset(actor):
    if not actor.has_perm('core.view_business_settlement'):raise PermissionDenied
    return WorkOrder.objects.filter(agreement__in=contract_queryset(actor),source_snapshot__schema=settlement.WORK_SCHEMA).select_related('agreement__supplier_contract__supplier','owner')

@login_required
@require_http_methods(['GET','POST'])
def work_new(request,contract_id):
    contract=get_object_or_404(contract_queryset(request.user),pk=contract_id);prices.actor_for(request.user,'core.submit_work_order');issue=None
    unit_source_cache={};verified_assets=set()
    from datetime import date
    observed=request.POST.get('work_date') or request.GET.get('pricing_date') or request.GET.get('work_date')
    try:price_date=date.fromisoformat(observed) if observed else None
    except ValueError:price_date=None;issue='实际施工日期无效'
    publications=[p for p in PricePublication.objects.filter(price__line__contract=contract).select_related('price') if prices.usable_publication(request.user,p,settlement=True,work_date=price_date,unit_source_cache=unit_source_cache,verified_assets=verified_assets)]
    rules=[r for r in RuleVersion.objects.filter(contract=contract,state='approved').order_by('-version') if settlement.state('rule',r.pk)=='approved'][:1]
    preview_key=request.POST.get('preview_key') or request.GET.get('preview_key');preview=request.session.get('business_work_previews',{}).get(preview_key,{})
    if preview and preview.get('contract_id')!=str(contract.pk):raise PermissionDenied('上传预览不属于当前协议')
    from . import document_access as access
    secure=access.enabled() and not access.is_admin(request.user)
    if secure and preview:
        from .scoped_work import validate_preview
        validate_preview(request.user,contract,preview)
    rows=preview.get('rows',[{'name':'','specification':'','unit':'','quantity':'','measurement_evidence_id':''}])
    if request.method=='POST':
        try:
            if request.POST.get('action')=='upload':
                if secure:
                    from .scoped_work import preview_upload
                    authorized_preview=preview_upload(request.user,contract,request.POST.get('upload_id'))
                    rows=authorized_preview['rows']
                else:
                    uploaded=request.FILES.get('file')
                    if not uploaded or uploaded.size>15*1024*1024 or Path(uploaded.name).suffix.lower() not in ('.xls','.xlsx','.xlsm'):raise ValidationError('请选择15MB以内的Excel工单或工程量清单')
                    directory=Path(settings.WORKBENCH_ROOT)/'formal-work-uploads';directory.mkdir(parents=True,exist_ok=True)
                    content=b''.join(uploaded.chunks());sha=hashlib.sha256(content).hexdigest();target=directory/(sha+Path(uploaded.name).suffix.lower())
                    if not target.exists():target.write_bytes(content)
                    elif hashlib.sha256(target.read_bytes()).hexdigest()!=sha:raise ValidationError('已保存原件损坏，不自动覆盖')
                    from backend.settlement.import_work import preview_workbook
                    grant_ids=[int(x) for x in request.POST.getlist('grant_users')]
                    rows=preview_workbook(request.user,contract,target,sha,grant_ids)
                if len(rows)>500:raise ValidationError('单工单最多500行，请按工程拆分')
                preview_key=uuid.uuid4().hex;previews=dict(request.session.get('business_work_previews',{}));previews[preview_key]=authorized_preview if secure else {'contract_id':str(contract.pk),'rows':rows}
                while len(previews)>10:previews.pop(next(iter(previews)))
                request.session['business_work_previews']=previews;return redirect(request.path+'?preview_key='+preview_key)
            if request.POST.get('checked')!='yes':raise ValidationError('请明确核对工单、工程量和协议价格')
            selected=[]
            for index,raw in enumerate(rows,1):
                pubid=request.POST.get(f'publication_{index}')
                if not pubid:raise ValidationError(f'第{index}行需人工选择协议正式单价，不自动猜测匹配')
                selected.append({'publication_id':pubid,'name':request.POST.get(f'name_{index}',''),'specification':request.POST.get(f'specification_{index}',''),
                    'unit':request.POST.get(f'unit_{index}',''),'quantity':request.POST.get(f'quantity_{index}',''),'measurement_evidence_id':raw['measurement_evidence_id'] if preview else request.POST.get(f'measurement_{index}'),
                    'category':request.POST.get(f'category_{index}','other'),'upload_evidence':raw.get('upload_evidence',{}),'_work_key':raw.get('work_key') or request.POST.get('work_key',''),
                    '_project_name':raw.get('project_name') or request.POST.get('project_name',''),'_work_date':raw.get('work_date') or request.POST.get('work_date','')})
            groups={}
            for row in selected:
                key=row.pop('_work_key');project=row.pop('_project_name');observed=row.pop('_work_date')
                group=groups.setdefault(key,{'project_name':project,'work_date':observed,'rows':[]})
                if group['project_name']!=project or group['work_date']!=observed:raise ValidationError('同一导入工单的项目或日期冲突，请核对原附件')
                group['rows'].append(row)
            if len(groups)>1 and request.POST.get('supersedes_id'):raise ValidationError('更正工单应单独提交，不混入新工单批次')
            token=uuid.UUID(request.POST.get('request_key'));created=[]
            with transaction.atomic():
                for key,group in groups.items():
                    request_token=uuid.uuid5(token,key) if len(groups)>1 else token
                    created.append(settlement.create_work_order(request.user,contract.pk,request.POST.get('rule_id'),key=key,project_name=group['project_name'],work_date=group['work_date'],lines=group['rows'],
                        reason=request.POST.get('reason',''),idempotency_key=request_token,supersedes_id=request.POST.get('supersedes_id') or None,simulated_business=request.POST.get('simulated_business')=='yes',
                        repair={'building':request.POST.get('repair_building',''),'location':request.POST.get('repair_location',''),'description':request.POST.get('repair_description',''),'reporter':request.user.get_username()} if any(request.POST.get(k) for k in ('repair_building','repair_location','repair_description')) else None))
            if len(created)>1:
                messages.success(request,f'已按附件原始工单顺序保存{len(created)}份草稿，尚未提交工程量审核。');return redirect('workbench:business_contract',contract_id=contract.pk)
            return redirect('workbench:business_work',work_id=created[0].pk)
        except EXPECTED as exc:issue=issue_text(exc)
    return render(request,'workbench/business/work_new.html',{'contract':contract,'rows':rows,'publications':publications,'rules':rules,'preview_key':preview_key or '',
        'secure_import':secure,'approved_work_uploads':__import__('backend.workbench.reviewed_uploads',fromlist=['approved']).approved(request.user,contract.cluster_id,excel=True) if secure else [],'users':get_user_model().objects.filter(is_active=True).exclude(username__startswith='system-'),'grouped_preview':any(row.get('work_key') for row in rows),'issue':issue,'request_key':uuid.uuid4(),'nav':'framework'},status=400 if issue else 200)

@login_required
@require_http_methods(['GET','POST'])
def work_detail(request,work_id):
    work=get_object_or_404(work_queryset(request.user),pk=work_id);issue=None
    if request.method=='POST':
        try:
            action=request.POST.get('action')
            if action=='calculate':
                draft=settlement.calculate(request.user,work.pk,reason=request.POST.get('reason',''),idempotency_key=request.POST.get('request_key'));return redirect('workbench:business_settlement',draft_id=draft.pk)
            settlement.transition_work(request.user,work.pk,action=action,reason=request.POST.get('reason',''),idempotency_key=request.POST.get('request_key'),expected_state=request.POST.get('expected_state'))
            return redirect('workbench:business_work',work_id=work.pk)
        except EXPECTED as exc:issue=issue_text(exc)
    latest_draft=work.settlementdraft_set.order_by('-revision').first()
    return render(request,'workbench/business/work_detail.html',{'work':work,'status':settlement.state('work_order',work.pk),'events':settlement.actions('work_order',work.pk),'can_calculate':not latest_draft or settlement.state('settlement',latest_draft.pk) in ('returned','withdrawn'),
        'drafts':[{'draft':d,'status':settlement.state('settlement',d.pk)} for d in work.settlementdraft_set.order_by('-revision')],'issue':issue,'request_key':uuid.uuid4(),'nav':'framework'},status=400 if issue else 200)

@login_required
@require_http_methods(['GET','POST'])
def settlement_detail(request,draft_id):
    draft=get_object_or_404(settlement.authorized_drafts(request.user),pk=draft_id);issue=None
    if request.GET.get('export')=='xlsx':
        from backend.settlement.export import export_settlement
        response=HttpResponse(export_settlement(draft),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');response['Content-Disposition']=f'attachment; filename="settlement-v{draft.revision}.xlsx"';return response
    if request.method=='POST':
        try:
            if request.POST.get('checked')!='yes':raise ValidationError('请明确核对结算版本与依据')
            settlement.decide_settlement(request.user,draft.pk,action=request.POST.get('action'),reason=request.POST.get('reason',''),snapshot_hash=request.POST.get('snapshot_hash'),idempotency_key=request.POST.get('request_key'),expected_state=request.POST.get('expected_state'))
            return redirect('workbench:business_settlement',draft_id=draft.pk)
        except EXPECTED as exc:issue=issue_text(exc)
    return render(request,'workbench/business/settlement_detail.html',{'draft':draft,'status':settlement.state('settlement',draft.pk),'events':settlement.actions('settlement',draft.pk),'issue':issue,'request_key':uuid.uuid4(),'nav':'framework'},status=400 if issue else 200)

QUALITY_LABELS={
    'NON_PRICE_OR_SUMMARY_NO_RATE_HEADER':('非价格资料或汇总表','未识别到单价列，属于汇总、说明或非价格表格，不作为单价来源'),
    'EXPLICIT_RATE_NEEDS_MISSING_FIELD_OR_SCOPE_REVIEW':('有单价但缺字段','表中有明确单价，但缺少单位、数量或适用范围，需补充后才能使用'),
    'PRICE_TEMPLATE_WITHOUT_SAVED_RATE':('空白价格模板','表格结构是价格表，但单价单元格为空或为零，属于未填报模板'),
    'ORIGINAL_VALUES_PRESERVED_BUSINESS_BASIS_PENDING':('金额与数量×单价不一致','已保留原表数值，需业务人员确认以哪个数值为准'),
    'NEW_NATIVE_ORIGINAL_AVAILABLE_PENDING_HUMAN_BUSINESS_BASIS':('PDF识别与Excel不一致','已找到对应的新版原生Excel行，请对照后确认以Excel为准'),
}
CELL_ROLES={'name':'名称','spec':'规格','unit':'单位','qty':'数量','quantity':'数量','rate':'单价','amount':'合价','seq':'序号','sequence':'序号'}

@login_required
@require_GET
def quality(request):
    prices.actor_for(request.user,'core.view_nativeexcelpricecandidate')
    path=Path(__file__).resolve().parents[2]/'runtime/registry/business-phase/quality-review.json'
    data=json.loads(path.read_text(encoding='utf8')) if path.exists() else {'status':'技术回查尚未生成'}
    mode=request.GET.get('mode','missing_sources');mode=mode if mode in ('missing_sources','amount_disagreements','pdf_excel_conflicts') else 'missing_sources'
    q=request.GET.get('q','').strip()[:150];records=data.get(mode,{}).get('records',[])
    if q:records=[r for r in records if q.casefold() in json.dumps(r,ensure_ascii=False).casefold()]
    records=[{**r,'display_label':r.get('path') or ' / '.join(r.get('original_basis',{}).get('contract_code_candidates',[])),
              'status_code':r.get('classification') or r.get('status',''),
              'display_status':QUALITY_LABELS.get(r.get('classification') or r.get('status',''),('待核查','需人工核对原表')),
              'cells':[{**c,'role_label':CELL_ROLES.get(c.get('role'),c.get('role'))} for c in r.get('cells',[])]} for r in records]
    return render(request,'workbench/business/quality.html',{'data':data,'mode':mode,'q':q,'page':Paginator(records,20).get_page(request.GET.get('page')),'nav':'review_center'})

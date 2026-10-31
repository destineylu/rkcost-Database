"""Raw candidate forms/history. No field confirmation or price publication."""
import json
import uuid
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import render,redirect
from django.views.decorators.http import require_GET,require_http_methods
from backend.core.validation import canonical_digest
from backend.pricing.access import authorized_candidate
from backend.pricing.draft_validation import EDIT_FIELDS
from backend.pricing.drafts import can_edit,read_history,initial_snapshot,save_draft,current_draft,checked_snapshot
from backend.pricing.mapping import NUMERIC,decimal_capacity
from backend.ingestion.storage import IngestionError
from backend.ingestion.access import open_evidence
from .services import evidence_projection
from .views import storage

ERRORS={'draft_stale_revision':'这条候选已有新修订，未覆盖。请保留输入并重新打开当前版本。',
    'draft_context_changed':'原件、归属或候选映射已变更，旧页面不能继续修改。',
    'draft_idempotency_conflict':'提交编号已用于其他内容，本次没有写入。请重新打开当前版本。',
    'draft_field_evidence_required':'缺少同一来源的具体字段定位。可改为记录待补证问题，不能用整文件确认价格。',
    'draft_invalid_value':'数值须为普通有限小数字符串；未知请明确选择，不能输入NaN、科学计数或超长数字。',
    'draft_no_change':'字段值没有变化。如需保留核对疑点，请选择“记录待补证问题”。',
    'draft_busy':'本机数据库正在处理另一笔写入。本次未保存，请稍后用同一提交重试。',
    'draft_corrupt':'草稿指纹或结构不一致，已停止读取；请核对修订记录。',
    'draft_notes_limit':'此草稿的待补证记录已达到100条，未新增记录。'}

def error_status(code):
    if code in ['draft_unavailable','price_candidate_unavailable','catalog_unavailable','evidence_unavailable']:return 404
    if code in ['draft_stale_revision','draft_context_changed','draft_idempotency_conflict']:return 409
    if code in ['draft_busy','draft_corrupt','price_mapping_unavailable','price_mapping_invalid','controlled_copy_corrupt','controlled_copy_not_verified']:return 503
    return 400

def failure(request,error):
    return render(request,'workbench/error.html',{'message':ERRORS.get(error.code,'候选不可访问或输入不符合要求，本次没有保存。')},status=error_status(error.code))

def context(actor,candidate_id,field):
    if field not in EDIT_FIELDS:raise IngestionError('draft_invalid_request')
    entry=authorized_candidate(actor,candidate_id)
    with open_evidence(entry['proof'].id,user=actor,storage=storage()):pass
    history=read_history(actor,entry);packet=entry['packet']
    latest=history[0] if history else None
    snapshot=latest.snapshot if latest else initial_snapshot(packet)
    selected=snapshot['fields'][field]
    raw=next((f for f in packet['fields'] if f['key']==field),None)
    proof=entry['proof'] if packet['text_kind']=='original_saved_excel_cells' else entry['auxiliary']
    locator=raw['locator'] if raw and packet['text_kind']=='original_saved_excel_cells' else proof.locator if proof else {}
    source=evidence_projection(entry['proof'])
    if packet['row_locator']['kind']=='pdf':source['page']=packet['row_locator']['page']
    allowed=can_edit(actor,entry)
    unchanged=not latest or latest.snapshot['origin']==packet
    return {'entry':entry,'row':packet,'source':source,'selected':selected,'field':field,'field_label':EDIT_FIELDS[field],
        'field_choices':list(EDIT_FIELDS.items()),'original_field':raw,'latest':latest,'snapshot':snapshot,
        'base_sha256':canonical_digest(packet),'expected_revision_id':str(latest.id) if latest else '',
        'idempotency_key':str(uuid.uuid4()),'evidence_id':str(proof.id) if proof else '',
        'locator_json':json.dumps(locator,ensure_ascii=False),'locator':locator,
        'can_edit':allowed and unchanged,'context_changed':not unchanged,'has_specific_proof':bool(proof),
        'form_value':selected['value'] if selected['value'] is not None else '',
        'form_state':'unknown' if selected['value'] is None else 'empty' if selected['value']=='' else 'text',
        'form_operation':'value' if proof else 'issue','form_reason':'','nav':'prices'}

@require_http_methods(['GET','POST'])
@login_required
def edit(request,candidate_id):
    if request.method=='GET':
        try:data=context(request.user,candidate_id,request.GET.get('field','unit_price_raw'))
        except IngestionError as e:return failure(request,e)
        if not data['can_edit']:return failure(request,IngestionError('draft_unavailable'))
        return render(request,'workbench/draft_edit.html',data)
    payload=None
    try:
        if request.content_type=='application/json':
            payload=json.loads(request.body)
        else:
            operation=request.POST.get('operation');state=request.POST.get('value_state')
            if operation=='value' and state not in ['text','unknown','empty']:raise IngestionError('draft_invalid_request')
            payload={'base_sha256':request.POST.get('base_sha256'),'expected_revision_id':request.POST.get('expected_revision_id') or None,
                'idempotency_key':request.POST.get('idempotency_key'),'operation':operation,'field':request.POST.get('field'),
                'value':request.POST.get('value','') if state=='text' else '' if state=='empty' else None,
                'reason':request.POST.get('reason'),'evidence_id':request.POST.get('evidence_id') if operation=='value' else None,
                'locator':json.loads(request.POST.get('locator','{}')) if operation=='value' else {}}
            if operation=='issue':payload['value']=None
        draft=save_draft(request.user,candidate_id,payload)
    except (json.JSONDecodeError,UnicodeDecodeError,ValueError,TypeError,ValidationError) as e:
        return failure(request,IngestionError('draft_invalid_request'))
    except IngestionError as e:
        status=error_status(e.code)
        if request.content_type=='application/json':return JsonResponse({'error':e.code,'business_approved':False},status=status)
        if status in [400,409,503] and isinstance(payload,dict):
            try:data=context(request.user,candidate_id,payload.get('field'))
            except IngestionError:return failure(request,e)
            data.update(error=ERRORS.get(e.code,'输入不符合要求，未保存。'),form_value=request.POST.get('value',''),
                form_state=request.POST.get('value_state','text'),form_reason=request.POST.get('reason',''),
                form_operation=request.POST.get('operation','value'),idempotency_key=request.POST.get('idempotency_key',''),
                expected_revision_id=request.POST.get('expected_revision_id',''),base_sha256=request.POST.get('base_sha256',''))
            return render(request,'workbench/draft_edit.html',data,status=status)
        return failure(request,e)
    if request.content_type=='application/json':return JsonResponse({'draft_id':str(draft.id),'revision':draft.revision,'business_approved':False,'publishable':False})
    messages.success(request,'候选修订已保存，旧值与依据保留；尚未完成独立审核或价格批准。')
    return redirect('workbench:price_history',candidate_id=candidate_id)

@require_GET
@login_required
def history(request,candidate_id):
    try:
        entry=authorized_candidate(request.user,candidate_id)
        with open_evidence(entry['proof'].id,user=request.user,storage=storage()):pass
        drafts=read_history(request.user,entry)
    except IngestionError as e:return failure(request,e)
    rows=[]
    for draft in drafts:
        field=draft.request['field'];before=checked_snapshot(draft.supersedes) if draft.supersedes_id else initial_snapshot(draft.snapshot['origin'])
        rows.append({'id':str(draft.id),'revision':draft.revision,'actor':draft.actor.username,'at':draft.created_at,
            'field':EDIT_FIELDS[field],'operation':{'value':'更正候选字段','issue':'记录待补证问题','prepare_review':'整理真实人工待核任务','human_review':'保存本人人工逐字段核对'}.get(draft.request['operation'],'记录修订'),
            'reason':draft.request['reason'],'before':before['fields'][field]['value'],'after':draft.snapshot['fields'][field]['value'],
            'evidence_id':draft.request['evidence_id'],'locator':draft.request['locator'],
            'snapshot_sha256':draft.snapshot_sha256,'origin_sha256':canonical_digest(draft.snapshot['origin']),
            'capacity':decimal_capacity(draft.snapshot['fields'][field]['value']) if field in NUMERIC else None})
    return render(request,'workbench/draft_history.html',{'row':entry['packet'],'revisions':rows,'nav':'prices'})

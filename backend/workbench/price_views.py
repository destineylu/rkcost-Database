"""Read-only price candidates. No price write, review, approval or calculation."""
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_GET
from backend.ingestion.storage import IngestionError
from backend.ingestion.access import open_evidence
from backend.pricing.access import visible_candidates,authorized_candidate
from backend.pricing.mapping import FIELDS
from backend.pricing.drafts import read_history,can_edit
from backend.pricing.draft_validation import EDIT_FIELDS
from .services import evidence_projection,contract_navigation
from .views import storage
from backend.pricing.workflow import blind,latest

STAGES={'contract_attachment_candidate':'合同清单附件候选','framework_quote_attachment':'框架报价附件候选'}
GAPS={'unit_price_unknown':'缺少可靠单价，保持未知','numeric_token_difference':'原词元与旧候选数字不同，待逐项决议',
    'scale_exceeds_10':'原词元小数位超过现有10位，不自动舍入','integer_digits_exceed_18':'原词元整数位超过现有18位，不自动截断',
    'invalid_syntax':'数字原文需要核对，不能直接写入金额字段','scan_fields_not_independently_verified':'扫描字段没有独立核实的证据，原页定位仅供复核',
    'description_is_summary_not_verbatim':'名称与规格为辅助摘要，不能当完整原文','quote_quantity_not_actual_work':'报价基数不能作为实际施工工程量',
    'case_assignment_differs':'旧候选案例与当前归属不同，须重新核对用途','document_association_unconfirmed':'资料与合同版本的关系尚未确认',
    'contract_authority_pending':'合同权威与适用口径待核','price_fields_not_reviewed':'价格字段尚未完成复核',
    'independent_review_missing':'未完成独立二审','price_not_approved':'尚未批准用于造价参考或结算',
    'scan_field_evidence_missing':'仅有原页/子目候选定位，尚无已核字段证据','unrecorded_value_difference':'候选与保存原值存在未决差异',
    'formula_cache_not_business_verified':'公式保存缓存尚未完成业务复核'}

def failure(request,code):
    message='候选不存在、资料未授权或归属已变更，需要重新生成映射。' if code=='price_candidate_unavailable' else '候选映射暂不可用，请核对映射包。原始资料没有被改动。'
    return render(request,'workbench/error.html',{'message':message},status=404 if code=='price_candidate_unavailable' else 503)

def summarize(entry):
    row=entry['packet']
    return dict(row,case=entry['association']['case'],stage_label=STAGES.get(row['stage'],'阶段待核'),
        gap_count=len(row['gaps'])+sum(len(f['issues']) for f in row['fields']))

@require_GET
@login_required
def candidates(request):
    try:rows=[summarize(r) for r in visible_candidates(request.user)]
    except IngestionError as e:return failure(request,e.code)
    stats={'total':len(rows),'native':sum(r['text_kind']=='original_saved_excel_cells' for r in rows),
        'scan':sum(r['text_kind']=='visual_summary_not_verbatim' for r in rows),'unknown':sum(r['unit_price_candidate'] is None for r in rows)}
    filters={'q':request.GET.get('q','')[:100],'kind':request.GET.get('kind',''),'issue':request.GET.get('issue','')}
    if filters['q']:
        q=filters['q'].casefold();rows=[r for r in rows if q in (r['id']+' '+(r['name_candidate'] or '')+' '+r['filename']+' '+r['case']).casefold()]
    if filters['kind']=='native':rows=[r for r in rows if r['text_kind']=='original_saved_excel_cells']
    elif filters['kind']=='scan':rows=[r for r in rows if r['text_kind']=='visual_summary_not_verbatim']
    if filters['issue']=='unknown':rows=[r for r in rows if r['unit_price_candidate'] is None]
    elif filters['issue']=='tokens':rows=[r for r in rows if r['numeric_difference_count']]
    page=Paginator(rows,15).get_page(request.GET.get('page'));parameters=request.GET.copy();parameters.pop('page',None)
    return render(request,'workbench/prices.html',{'page':page,'stats':stats,'filters':filters,'page_query':parameters.urlencode(),'nav':'prices'})

@require_GET
@login_required
def candidate_detail(request,candidate_id):
    field=request.GET.get('field','unit_price_raw')
    if field not in FIELDS:return failure(request,'price_candidate_unavailable')
    try:
        entry=authorized_candidate(request.user,candidate_id);proof=entry['proof']
        with open_evidence(proof.id,user=request.user,storage=storage()):pass
        is_blind=blind(request.user,candidate_id)
        drafts=[] if is_blind else read_history(request.user,entry)
    except IngestionError as e:return failure(request,e.code)
    row=summarize(entry);fields=[dict(f,issues_display=[GAPS.get(i,'待核问题：'+i) for i in f['issues']]) for f in row['fields']]
    selected=next(f for f in fields if f['key']==field);source=evidence_projection(proof)
    real_review=None
    from backend.pricing.real_loop import authorized_task,SELECTED_CANDIDATES
    from backend.pricing.review_batch import member
    if candidate_id in SELECTED_CANDIDATES or member(candidate_id):
        try:
            authorized_task(request.user,candidate_id)
            real_review=drafts[0].snapshot.get('real_review') if drafts else None
        except IngestionError:pass
    if row['row_locator']['kind']=='pdf':source['page']=row['row_locator']['page']
    return render(request,'workbench/price_detail.html',{'row':row,'fields':fields,'selected':selected,
        'contract_navigation':contract_navigation(request.user,entry['association']['contract_id']),
        'source':source,'association':entry['association'],'gaps':[GAPS.get(i,'待核问题：'+i) for i in row['gaps']],
        'auxiliary':evidence_projection(entry['auxiliary']) if entry['auxiliary'] else None,'nav':'prices',
        'draft_count':len(drafts),'latest_draft':drafts[0] if drafts else None,
        'draft_fields':[{**value,'label':EDIT_FIELDS[key]} for key,value in drafts[0].snapshot['fields'].items()] if drafts else [],
        'workflow_price':latest(candidate_id),'workflow_blind':is_blind,
        'real_review':real_review,
        'can_edit':not is_blind and can_edit(request.user,entry) and (not drafts or drafts[0].snapshot['origin']==entry['packet'])})

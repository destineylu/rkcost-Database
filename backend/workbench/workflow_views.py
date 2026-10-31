"""One price submission and independent review workflow, server-rendered and local."""
import uuid
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.shortcuts import render,redirect
from django.views.decorators.http import require_http_methods,require_GET
from backend.core.models import PriceRevision, Evidence, ExtractionSnapshot, PricePublication
from backend.core.validation import canonical_digest
from backend.catalog.authority import proof_manifest
from backend.catalog.policy import fresh_actor,has_review_grants
from backend.ingestion.storage import IngestionError
from backend.pricing import workflow as flow
from backend.pricing.drafts import current_draft,checked_snapshot,can_edit
from backend.pricing.draft_validation import EDIT_FIELDS
from backend.pricing.mapping import pointer_value,FIELDS

SALT='T10-price-field-proof-v1'
VALUE_CHOICES={'tax_basis':[('included','含税'),('excluded','不含税')],
 'supply_mode':[('contractor_supplied','施工方供料'),('owner_supplied','甲供'),('mixed','混合供料')],
 'currency':[('CNY','人民币（CNY）')],
 'stage':[('estimate','估算'),('tender_initial','首次报价'),('tender_revised','修订报价'),
 ('contract_attachment_candidate','合同附件候选'),('contract_signed','已签合同清单'),
 ('change_submitted','变更提报'),('audit_opinion','审核意见'),('final_approved','最终批准'),
 ('paid','已付款'),('framework_quote_attachment','框架报价附件')]}
ERRORS={'workflow_unavailable':'账号没有本资料的操作权限。',
 'workflow_source_issues':'原始候选仍有扫描、数字差异或证据缺口，请先解决，不能发布。',
 'workflow_authority_pending':'合同权威及适用口径尚未确认。',
 'workflow_authority_changed':'合同已有新版本，需要按新版本重新核对。',
 'workflow_independent_people_required':'审核与批准必须由独立人员执行。',
 'workflow_arbitration_required':'两次核对有分歧，必须先仲裁。',
 'workflow_accepted_second_required':'二审尚未通过。退回或补证后须重新提报。',
 'workflow_original_value_differs':'本批仅支持与干净原始单元格一致的单价，不能直接改价。',
 'workflow_draft_issues':'存在未解决的草稿问题，请先处理。',
 'workflow_stale_revision':'版本已经变化，请刷新后重新核对。',
 'workflow_blind_review_required':'请先完成独立二审，不能先读取提报内容。',
 'workflow_explicit_check_required':'请逐项核对原始依据并勾选确认。'}


def message(code):
    return ERRORS.get(code,'当前操作被阻断，请重新核对资料与版本。原因：'+code)


def locator_label(locator):
    return locator.get('worksheet','')+' · '+locator.get('cell_range','') if locator.get('kind')=='excel' else locator.get('block',str(locator))


def display_value(key,value):
    if value is None:return '原表空值 / 未知'
    return dict(VALUE_CHOICES.get(key,[])).get(value,value)


def state_display(state,price):
    if state['usable']:return '可用于历史单价参考'
    if state['code']=='workflow_not_published':
        second=price.reviews.filter(slot='review_2').first()
        if not second:return '等待独立二审'
        if second.outcome=='reject':return '二审退回，请重新核对并提报新版本'
        if second.outcome=='needs_evidence':return '二审要求补充依据，请补证后重新提报'
        first=price.reviews.get(slot='review_1')
        if first.label_sha256!=second.label_sha256 and not price.reviews.filter(slot='arbitration').exists():return '两次核对有分歧，等待第三人仲裁'
        return '已完成核对，等待第三人批准用途'
    return '依据、权限或版本已变化，本条暂不可使用，请重新核对'


def error(request,code):
    return render(request,'workbench/error.html',{'message':message(code)},status=404 if code.endswith('unavailable') else 409)


def options(actor,entry,contract):
    choices=[]
    for proof in flow.proofs_for(actor,contract):
        base={'evidence_id':str(proof.id),'manifest_sha256':canonical_digest(proof_manifest(proof))}
        choices.append({'token':signing.dumps({**base,'locator':proof.locator},salt=SALT),
            'label':proof.occurrence.registry_id+' · '+locator_label(proof.locator)+' · '+(proof.raw_text or '')[:110],
            'id':str(proof.id),'locator':proof.locator})
        if proof.locator.get('kind')=='excel':
            extraction=ExtractionSnapshot.objects.get(pk=proof.raw_observation['extraction_id'])
            row=pointer_value(extraction.payload,proof.raw_observation['payload_pointer'])
            for coordinate,cell in row.get('cells',{}).items():
                choices.append({'token':signing.dumps({**base,'locator':cell['locator']},salt=SALT),
                    'label':proof.occurrence.registry_id+' · '+coordinate+' · '+str(cell.get('value') or '')[:110],
                    'id':str(proof.id),'locator':cell['locator']})
    return choices


def form_rows(entry,choices,post=None,defaults=None):
    defaults=defaults or {f['key']:{'value':f['source_text'],'evidence_id':f['evidence_id'],'locator':f['locator']} for f in entry['packet']['fields']}
    result=[]
    for key,label in EDIT_FIELDS.items():
        initial=defaults.get(key,{})
        token=next((c['token'] for c in choices if c['id']==initial.get('evidence_id') and c['locator']==initial.get('locator')), '')
        result.append({'key':key,'label':label,'value':post.get(key,'') if post is not None else (initial.get('value') or ''),
            'selected':post.get(key+'_proof','') if post is not None else token,'choices':choices,
            'value_choices':[{'value':v,'label':l} for v,l in VALUE_CHOICES.get(key,[])]})
    return result


def posted_fields(post):
    fields={}
    for key in EDIT_FIELDS:
        try: item=signing.loads(post.get(key+'_proof',''),salt=SALT,max_age=7200)
        except signing.BadSignature: flow.fail('field_evidence')
        proof=Evidence.objects.select_related('occurrence__asset').filter(pk=item['evidence_id']).first()
        if not proof or canonical_digest(flow.proof_manifest(proof))!=item['manifest_sha256']: flow.fail('proof_changed')
        value=post.get(key,'')
        if key in ['quantity_raw','amount_raw'] and value=='':value=None
        fields[key]={'value':value,'evidence_id':item['evidence_id'],'locator':item['locator']}
    return fields


@require_GET
@login_required
def index(request):
    rows=[]
    for price in PriceRevision.objects.filter(source_snapshot__schema=flow.SCHEMA).order_by('-created_at'):
        try:
            price=flow.authorized_price(request.user,price.id)
            is_blind=flow.blind(request.user,price.input_key)
            state=flow.reference_state(request.user,price) if not is_blind else None
            rows.append({'price':price,'blind':is_blind,'state':state,'status_label':state_display(state,price) if state else '待独立二审',
                'display_name':price.source_snapshot['origin']['name_candidate']})
        except IngestionError: continue
    return render(request,'workbench/price_reviews.html',{'rows':rows,'nav':'price_reviews'})


@require_http_methods(['GET','POST'])
@login_required
def submit(request,candidate_id):
    try:
        entry,contract=flow.context(request.user,candidate_id,review=True)
        if flow.blind(request.user,candidate_id) or not can_edit(request.user,entry): return error(request,'workflow_unavailable')
        choices=options(request.user,entry,contract)
        previous=flow.latest(candidate_id);draft=current_draft(entry['packet'])
        defaults=checked_snapshot(draft)['fields'] if draft else None
        failure=None
        if request.method=='POST':
            try:
                payload={'fields':posted_fields(request.POST),'reason':request.POST.get('reason',''),'checked':request.POST.get('checked')=='yes',
                    'base_sha256':request.POST.get('base_sha256',''),'expected_price_id':request.POST.get('expected_price_id') or None,
                    'expected_draft_id':request.POST.get('expected_draft_id') or None,'idempotency_key':request.POST.get('idempotency_key','')}
                result=flow.submit(request.user,candidate_id,payload)
                messages.success(request,'已保存单价版本与第一人核对。等待独立二审，尚不可参考。')
                return redirect('workbench:price_review',price_id=result.id)
            except IngestionError as exc: failure=message(exc.code)
        return render(request,'workbench/price_submit.html',{'entry':entry,'contract':contract,'nav':'price_reviews',
            'rows':form_rows(entry,choices,request.POST if request.method=='POST' else None,defaults),'error':failure,
            'reason':request.POST.get('reason',''),'idempotency_key':request.POST.get('idempotency_key') or str(uuid.uuid4()),
            'base_sha256':request.POST.get('base_sha256') or canonical_digest(entry['packet']),
            'expected_price_id':request.POST.get('expected_price_id',str(previous.id) if previous else ''),
            'expected_draft_id':request.POST.get('expected_draft_id',str(draft.id) if draft else '')},status=409 if failure else 200)
    except IngestionError as exc:return error(request,exc.code)


@require_http_methods(['GET','POST'])
@login_required
def detail(request,price_id):
    try:
        price=flow.authorized_price(request.user,price_id)
        entry,contract=flow.context(request.user,price.input_key)
        is_blind=flow.blind(request.user,price.input_key)
        # Hide all old first labels as well while a newer version awaits blind review.
        if is_blind and flow.latest(price.input_key).id!=price.id:return error(request,'workflow_unavailable')
        actor=fresh_actor(request.user);first=price.reviews.filter(slot='review_1').first();second=price.reviews.filter(slot='review_2').first()
        has_grants=has_review_grants(actor,flow.version_sources(contract))
        can_second=bool(has_grants and actor.has_perm('core.add_reviewdecision') and first and actor.pk!=first.reviewer_id and not second)
        independent=bool(first and second and actor.pk not in [first.reviewer_id,second.reviewer_id])
        can_publish=has_grants and independent and second.outcome=='accept' and actor.has_perm('core.publish_price')
        failure=None
        if request.method=='POST':
            try:
                action=request.POST.get('action','')
                fields=posted_fields(request.POST) if action=='second' and request.POST.get('outcome')=='accept' else {}
                flow.act(actor,price.id,{'action':action,'outcome':request.POST.get('outcome','accept'),'fields':fields,
                    'reason':request.POST.get('reason',''),'checked':request.POST.get('checked')=='yes',
                    'expected_sha256':request.POST.get('expected_sha256',''),'idempotency_key':request.POST.get('idempotency_key','')})
                messages.success(request,{'second':'独立二审已保存。','arbitration':'仲裁意见已保存，仍需单独批准。','publish':'已发布历史单价参考；没有批准结算。'}[action])
                return redirect('workbench:price_review',price_id=price.id)
            except IngestionError as exc:failure=message(exc.code)
        choices=options(actor,entry,contract) if can_second else []
        reviews=[] if is_blind else list(price.reviews.select_related('reviewer').order_by('created_at'))
        comparisons=[]
        if not is_blind and first and second and second.outcome=='accept':
            for key,label in EDIT_FIELDS.items():
                a=first.label['fields'][key];b=second.label['fields'][key]
                comparisons.append({'label':label,'first':display_value(key,a['value']),'second':display_value(key,b['value']),'different':a!=b})
        for r in reviews:
            r.slot_label={'review_1':'第一人核对','review_2':'独立二审','arbitration':'分歧仲裁'}[r.slot]
            r.outcome_label={'accept':'已核对','reject':'退回重报','needs_evidence':'需要补证'}[r.outcome]
        state=flow.reference_state(actor,price) if not is_blind else {'usable':False,'code':'workflow_blind_review_required'}
        return render(request,'workbench/price_review.html',{'price':price,'entry':entry,'contract':contract,
            'blind':is_blind,'reviews':reviews,'comparisons':comparisons,'nav':'price_reviews','error':failure,
            'can_second':can_second,'can_publish':can_publish,'has_arbitration':price.reviews.filter(slot='arbitration').exists(),
            'disagreement':bool(first and second and first.label_sha256!=second.label_sha256),
            'state':state,'status_label':state_display(state,price) if not is_blind else '待独立二审',
            'publication':PricePublication.objects.filter(price=price).first() if not is_blind else None,
            'rows':form_rows(entry,choices,request.POST if failure else None) if can_second else [],
            'price_fields':[{**f,'label':EDIT_FIELDS[k],'display_value':display_value(k,f['value']),'position':locator_label(f['locator'])} for k,f in price.source_snapshot['label']['fields'].items()] if not is_blind else [],
            'tax_label':display_value('tax_basis',price.tax_basis),'supply_label':display_value('supply_mode',price.supply_mode),
            'idempotency_key':request.POST.get('idempotency_key') or str(uuid.uuid4()),'reason':request.POST.get('reason',''),
            'versions':PriceRevision.objects.filter(input_key=price.input_key).order_by('-created_at') if not is_blind else [],
            'can_resubmit':not is_blind and can_edit(actor,entry) and bool(second)},status=409 if failure else 200)
    except IngestionError as exc:return error(request,exc.code)

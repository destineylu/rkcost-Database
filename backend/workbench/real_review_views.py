"""One assigned real candidate, with explicit human field decisions."""
import copy
import uuid
from pathlib import Path
from django.http import FileResponse
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render,redirect
from django.views.decorators.http import require_http_methods
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from backend.pricing.real_loop import (authorized_task,check_baseline,task_history,save_review,
    REVIEW_FIELDS,CORE_FIELDS,STATES,position,CANDIDATE,STEP2_CANDIDATES)
from backend.pricing.drafts import checked_snapshot

ERRORS={
    'human_attestation_required':'请由本人核对后勾选声明。',
    'reason_required':'请填写本次核对结论。',
    'invalid_field_decision':'字段判断不完整：已核对项需要明确值及证据；未知项不得填写推测值。',
    'correction_reason_required':'更改原值后，请填写该字段的更正理由。',
    'wrong_evidence':'证据位置不属于当前字段，请重新选择。',
    'numeric_issue':'数值格式或精度不适合保存，请核对原文。',
    'stale_revision':'已有新修订，请重新打开页面后核对。',
    'context_changed':'来源或合同关联已变化，请重新核对资料。',
    'association_changed':'合同关联已变化，本次暂不能保存。',
    'idempotency_conflict':'提交编号已用于另一份结果，请重新打开页面。',
    'busy':'资料正在保存，请稍后重试。',
    'source_value_missing':'原资料该字段没有可核对值，不能在此页补造；请保留未知，保存待补资料或有理由排除。',
}


def feedback_reason(field):
    """Display the existing core confirmation requirements; never decides or saves a status."""
    from backend.pricing.mapping import NUMERIC,decimal_capacity
    value=field['value'];state=field['state']
    if state!='confirmed':
        return '原资料未提供可核对值，保持未知；可保存为需进一步核实' if field.get('empty_original') else '仍为未知，不能确认价格事实' if state=='unknown' else '尚未完成判断'
    if not value or not value.strip():return '缺少可核对的明确值'
    if field['evidence_id'] not in [p['id'] for p in field['choices']]:return '缺少本字段的原文确认依据'
    comparable=lambda text: text.replace('\r\n','\n').replace('\r','\n') if isinstance(text,str) else text
    if comparable(value)!=comparable(field['before']['value']) and not field['reason'].strip():return '已修改原值，尚未填写更正理由'
    if field['key'] in NUMERIC and decimal_capacity(value)['state']!='fits_28_10':return '数值格式或精度无法保存，请核对原值'
    return ''


def readable_issues(issues):
    # Translation only; eligibility continues to use the original diagnostics unchanged.
    labels={'unit_price_unknown':'单价未知','numeric_token_difference':'提取值与原文数值不同，尚未处理',
        'unrecorded_value_difference':'提取值与原文不同，尚未处理','scale_exceeds_10':'小数精度超过可保存范围',
        'invalid_syntax':'数值格式无法确认','integer_digits_exceed_18':'整数位数超过可保存范围',
        'formula_cache_not_business_verified':'公式缓存结果尚未与原表核对',
        'unknown':'原资料未提供可核对值'}
    result=[]
    for text in issues:
        for code,label in labels.items():text=text.replace(code,label)
        if text not in result:result.append(text)
    return result


def javascript(request):
    return FileResponse((Path(__file__).parent/'static/workbench/human-review.js').open('rb'),content_type='text/javascript')


@require_http_methods(['GET','POST'])
@login_required
def review(request,candidate_id):
    from backend.pricing.review_batch import member,prepare_candidate,navigation
    batch_member=member(candidate_id)
    if batch_member:
        from backend.pricing.real_loop import entry_for,first_assignment
        try:
            entry=entry_for(request.user,candidate_id)
            if not first_assignment(candidate_id):
                if request.method=='POST' and request.POST.get('action')=='prepare':
                    prepare_candidate(request.user,candidate_id)
                    return redirect('workbench:real_review',candidate_id=candidate_id)
                return render(request,'workbench/batch_prepare.html',{'nav':'review_batch','candidate':entry['packet'],
                    'batch_navigation':navigation(request.user,candidate_id)})
        except IngestionError:
            return render(request,'workbench/error.html',{'message':'冻结候选不可用或原始证据/归属已变化。'},status=409)
    try:
        entry,assignment=authorized_task(request.user,candidate_id)
        original=checked_snapshot(assignment)['real_review']
        proofs=check_baseline(request.user,entry,original)
        history=task_history(request.user,entry)
    except IngestionError:
        return render(request,'workbench/error.html',{'message':'该单条任务未分配给当前账号，或原始资料及关联已变化。'},status=404)
    latest=history[0]['revision'];current=history[0]['meta']
    if not current:
        return render(request,'workbench/error.html',{'message':'候选已有其他更改，请重新整理本条待核任务。'},status=409)
    values=copy.deepcopy(current['fields']);unresolved='\n'.join(current['unresolved'])
    from backend.pricing.file_review import numeric_presentation,source_missing,reviewed_source_gaps
    presentation=numeric_presentation(entry['packet'])
    for name,item in presentation.items():
        if values[name]['value']==item['source']:values[name].update(value=item['value'],reason=item['reason'])
    from backend.pricing.file_review import CURRENCY_DEFAULT_REASON
    if values['currency']['value'] is None:values['currency']['reason']=values['currency']['reason'] or CURRENCY_DEFAULT_REASON
    empty_keys=[k for k in CORE_FIELDS if source_missing(entry['packet'],k,current['fields'][k]['value'])]
    reason='';issue=None;status=200;disposition='exclude' if current['status']=='EXCLUDED' else 'review'
    key=str(uuid.uuid4());base=canonical_digest(entry['packet']);expected=str(latest.id)
    byid={str(p.id):p for p in proofs}
    if request.method=='POST':
        key=request.POST.get('idempotency_key','');base=request.POST.get('base_sha256','');expected=request.POST.get('expected_revision_id','')
        reason=request.POST.get('reason','');unresolved=request.POST.get('unresolved','')
        disposition=request.POST.get('disposition','review')
        for field in REVIEW_FIELDS:
            # Archive-scope candidates are no longer a human-review control.
            # Preserve the saved value server-side; do not accept obsolete form edits.
            if field not in CORE_FIELDS:continue
            state=request.POST.get(field+'_state','');pid=request.POST.get(field+'_proof','') or None
            native=next((f for f in entry['packet']['fields'] if f['key']==field),None)
            proof=byid.get(pid)
            locator=copy.deepcopy(native['locator'] if native and proof else proof.locator if proof else {})
            values[field]={'value':request.POST.get(field+'_value','') or None,'state':state,
                'evidence_id':pid,'locator':locator,'reason':request.POST.get(field+'_reason','')}
            if state=='unknown':values[field].update(value=None,evidence_id=None,locator={})
        if values['currency']['value'] is None:values['currency']['reason']=values['currency']['reason'] or CURRENCY_DEFAULT_REASON
        try:
            for field in empty_keys:
                item=values[field]
                if item['value'] is not None:raise IngestionError('real_loop_source_value_missing')
                if item['state'] in STATES:
                    item.update(value=None,state='unknown',evidence_id=None,locator={},
                        reason=item['reason'] or '原始资料未提供可核对值；本人检查后保留未知，不形成已确认价格。')
            result=save_review(request.user,candidate_id,{'base_sha256':base,'expected_revision_id':expected,
                'idempotency_key':key,'fields':values,'unresolved':[t.strip() for t in unresolved.splitlines() if t.strip()],
                'reason':reason,'human_checked':request.POST.get('human_checked')=='yes','disposition':disposition})
        except (IngestionError,ValueError,TypeError) as exc:
            code=getattr(exc,'code','real_loop_invalid_request').removeprefix('real_loop_')
            issue=ERRORS.get(code,'提交内容不完整或资料不可用，请核对后重试。')
            if code=='invalid_field_decision':
                missing=[REVIEW_FIELDS[k] for k,v in values.items() if v['state']=='confirmed' and (not v['value'] or not v['evidence_id'])]
                if missing:issue='本次未保存：'+ '、'.join(missing)+'选择了已核对，但缺少明确值或原文依据。已有原值的核心字段须补齐依据；原表空缺项保持未知。'
            status=409 if code in ['stale_revision','context_changed','association_changed','idempotency_conflict','busy'] else 400
        else:
            saved_status=result.snapshot['real_review']['status']
            saved_meta=result.snapshot['real_review']
            saved_label='人工核对已完成，原资料缺项；不进入已确认价格参考。' if reviewed_source_gaps(entry['packet'],saved_meta) else {'HUMAN_CONFIRMED':'已人工确认价格。','NEEDS_REVIEW':'仍有资料需进一步核实，本次核对记录已保留。','EXCLUDED':'已排除。'}[saved_status]
            messages.success(request,'保存成功：'+saved_label+' 修订 '+str(result.revision)+'，操作者 '+request.user.username+'。')
            if empty_keys:messages.info(request,'已保存本次检查：'+ '、'.join(REVIEW_FIELDS[k] for k in REVIEW_FIELDS if k in empty_keys)+'原资料未提供，仍保持未知；本条暂不作为已确认历史价格。')
            if batch_member and request.POST.get('save_next')=='yes':
                nav=navigation(request.user,candidate_id)
                if nav and nav['next']:return redirect('workbench:real_review',candidate_id=nav['next'])
                return redirect('workbench:review_batch')
            return redirect('workbench:real_review',candidate_id=candidate_id)
    fields=[]
    for name,label in REVIEW_FIELDS.items():
        item=values[name];native=next((f for f in entry['packet']['fields'] if f['key']==name),None)
        choices=[p for p in proofs if not native or str(p.id)==native['evidence_id']]
        fields.append({'key':name,'label':label,**item,'before':original['fields'][name],
            'source':native['source_text'] if native else None,'excerpt':native['candidate_text'] if native else None,
            'native':bool(native),'location':position(native['locator']) if native else '',
            'optional':name not in CORE_FIELDS,
            'empty_original':name in empty_keys,
            'scan':entry['packet']['text_kind']=='visual_summary_not_verbatim',
            'difference':bool(native and name not in presentation and entry['packet']['text_kind']=='original_saved_excel_cells' and native['source_text']!=native['candidate_text']),
            'presentation':presentation.get(name),
            'issues':[i for i in native['issues'] if name not in presentation or i not in ['numeric_token_difference','scale_exceeds_10']] if native else [],
            'choices':[{'id':str(p.id),'label':p.occurrence.registry_id+' · '+position(native['locator'] if native else p.locator)} for p in choices]})
    core=[f for f in fields if not f['optional']]
    for f in core:
        f['blocker']=feedback_reason(f)
        f['readable_issues']=readable_issues(f['issues'])
        if not f['blocker']:f.update(difference=False,issues=[],readable_issues=[])
    blockers=[{'key':f['key'],'label':f['label'],'reason':f['blocker']} for f in core if f['blocker']]
    actionable=[b for b in blockers if b['key'] not in empty_keys]
    limitations=[f for f in core if f['empty_original']]
    saved_review=request.method=='GET' and current['actor_kind']=='human'
    gap_reviewed=reviewed_source_gaps(entry['packet'],current)
    feedback={'fields':core,'status':current['status'],'failed':bool(issue),'saved':saved_review,'gap_reviewed':gap_reviewed,
        'revision':latest.revision,'actor':latest.actor.username}
    for record in history:
        if record['meta']:
            record['changes']=[{'label':REVIEW_FIELDS[k],'before':record['before']['fields'][k] if record['before'] else None,
                'after':v} for k,v in record['meta']['fields'].items()]
    return render(request,'workbench/real_review.html',{'nav':'prices','candidate':entry['packet'],
        'sample_stage':'STEP 3.5' if batch_member else 'REAL PRICE LOOP 1' if candidate_id==CANDIDATE else 'STEP 2',
        'batch_navigation':navigation(request.user,candidate_id) if batch_member else None,'disposition':disposition,
        'sample_links':[{'id':id,'active':id==candidate_id} for id in STEP2_CANDIDATES] if candidate_id in STEP2_CANDIDATES else [],
        'row_position':position(entry['packet']['row_locator']),
        'fields':fields,'states':STATES.items(),'history':history,'current':current,'latest':latest,
        'proofs':[{'id':str(p.id),'label':p.occurrence.registry_id+' · '+position(p.locator),
            'text':p.raw_text,'path':p.occurrence.original_path} for p in proofs],
        'base_sha256':base,'expected_revision_id':expected,'idempotency_key':key,
        'reason':reason,'unresolved':unresolved,'issue':issue,'blockers':blockers,'feedback':feedback,
        'actionable':actionable,'limitations':limitations,'saved_review':saved_review,'gap_reviewed':gap_reviewed,
        'human_checked':request.method=='POST' and request.POST.get('human_checked')=='yes',
        'missing_fields':[REVIEW_FIELDS[k] for k in REVIEW_FIELDS if k in empty_keys]},status=status)

"""Focused row UI; shared decisions are signed, writes use the existing row service."""
import copy
import uuid
from urllib.parse import urlencode
from django.contrib.auth.decorators import login_required
from django.shortcuts import render,redirect
from django.urls import reverse
from django.views.decorators.http import require_POST
from backend.ingestion.storage import IngestionError
from backend.pricing.file_review import (load_file,preview,price_fields,review_notes,issues,sign,unsign,SHARED,NUMERIC,human_field_confirmed,source_missing)
from backend.pricing.mapping import FIELDS
from backend.pricing.real_loop import save_review,STATES,CORE_FIELDS,REVIEW_FIELDS,first_assignment
from backend.pricing.drafts import checked_snapshot
from .real_review_views import feedback_reason,readable_issues


def exception_keys(row,method):
    packet=row['entry']['packet'];keys=set()
    for f in packet['fields']:
        flags=set(f['issues'])
        if f['key'] in row['numeric_presentation']:flags-={'numeric_token_difference','scale_exceeds_10'}
        if (flags and not human_field_confirmed(row,f['key'])) or not row['values'][f['key']] or not f['evidence_id']:keys.add(f['key'])
    if 'T04-Q04' in packet['gaps'] and not human_field_confirmed(row,'specification'):keys.add('specification')
    if 'T04-Q03' in packet['gaps'] and not human_field_confirmed(row,'unit_raw'):keys.add('unit_raw')
    if any(i.startswith('金额复算不符') for i in issues(row,method)):keys.update(NUMERIC)
    if row['status']=='NEEDS_REVIEW':
        keys.update(k for k in FIELDS if row['meta']['fields'][k]['state']!='confirmed')
    return [k for k in FIELDS if k in keys]


def context_row(actor,envelope):
    file=load_file(actor,envelope['source_id'],envelope['token']['worksheet'])
    fresh=file['token'];old=envelope['token'];key=envelope['candidate_id']
    if ({k:v for k,v in fresh.items() if k!='heads'}!={k:v for k,v in old.items() if k!='heads'}
        or fresh['heads'].get(key)!=old['heads'].get(key)):
        raise IngestionError('file_review:来源或本子目已有新修订，请回清单刷新后重新核对。')
    row=next((r for r in file['rows'] if r['id']==envelope['candidate_id']),None)
    if not row or not row['meta'] or row['status'] in ['HUMAN_CONFIRMED','EXCLUDED']:
        raise IngestionError('file_review:子目已处理或不可用；已确认项无需再次确认。')
    return file,row


def page(request,envelope,values=None,issue=None,status=200,reason='',unresolved=None):
    file,row=context_row(request.user,envelope)
    fields=values or price_fields(row);keys=exception_keys(row,envelope['method'])
    native={f['key']:f for f in row['entry']['packet']['fields']}
    display=copy.deepcopy(fields)
    original=checked_snapshot(first_assignment(row['id']))['real_review']
    for k,item in envelope['shared'].items():display[k]={**item,'locator':{}}
    for k in ['source_file','original_position',*FIELDS]:
        if k not in keys:display[k]['state']='confirmed'
    core=[]
    for k,label in REVIEW_FIELDS.items():
        if k not in CORE_FIELDS:continue
        f={'key':k,'label':label,**display[k],
            'before':original['fields'][k],
            'empty_original':source_missing(row['entry']['packet'],k,row['meta']['fields'][k]['value']),
            'choices':[{'id':pid} for pid in original['baseline']['proofs'] if k not in native or pid==native[k]['evidence_id']]}
        f['blocker']=feedback_reason(f);core.append(f)
    blockers=[{'key':f['key'],'label':f['label'],'reason':f['blocker']} for f in core if f['blocker']]
    return render(request,'workbench/file_exception.html',{
        'nav':'review_batch','file':file,'row':row,'issues':readable_issues(issues(row,envelope['method'])),
        'current':row['meta'],'blockers':blockers,'feedback':{'fields':core,'status':row['status'],'failed':bool(issue)},
        'actionable':[b for b in blockers if not next(f for f in core if f['key']==b['key'])['empty_original']],
        'limitations':[f for f in core if f['empty_original']],'saved_review':False,
        'exceptions':[{'key':k,'label':FIELDS[k],**fields[k],'original':native[k]['source_text'],
            'empty_original':source_missing(row['entry']['packet'],k,row['meta']['fields'][k]['value']),
            'location':native[k]['locator']['cell_range']} for k in keys],
        'ordinary':[{'key':k,'label':v,'value':fields[k]['value']} for k,v in FIELDS.items() if k not in keys],
        'shared':[{'key':k,'label':v,**envelope['shared'][k]} for k,v in SHARED.items()],
        'states':STATES.items(),'exception_token':sign(envelope),'issue':issue,'reason':reason,
        'unresolved':'\n'.join(n for n in review_notes(row) if n!='合同及附件归属、执行版本、价格阶段需本人核对。') if unresolved is None else unresolved},status=status)


def open_exception(request,source_id,token,shared,method,checked,candidate_id):
    # Reuse the existing file validation, including common evidence and explicit attribution.
    preview(request.user,source_id,token,shared,[candidate_id],{},method,
        '文件共享背景沿用至异常核对；子目尚未确认。',[],checked)
    envelope={'source_id':source_id,'token':token,'shared':shared,'method':method,
        'candidate_id':candidate_id,'key':str(uuid.uuid4())}
    return page(request,envelope)


@require_POST
@login_required
def save(request,source_id):
    try:
        envelope=unsign(request.POST.get('exception_token',''))
        if envelope['source_id']!=source_id:raise IngestionError('file_review:页面不属于当前文件。')
        file,row=context_row(request.user,envelope)
        fields=price_fields(row);keys=exception_keys(row,envelope['method'])
        byid={str(p.id):p for p in file['proof_objects']}
        for k,item in envelope['shared'].items():
            fields[k]={**item,'locator':copy.deepcopy(byid[item['evidence_id']].locator) if item['evidence_id'] else {}}
        for k in ['source_file','original_position',*FIELDS]:
            if k not in keys:fields[k]['state']='confirmed'
        for k in keys:
            if source_missing(row['entry']['packet'],k,row['meta']['fields'][k]['value']):
                if request.POST.get(k+'_value',''):raise IngestionError('file_review:原资料未提供'+FIELDS[k]+'，不能补造值；请保留未知。')
                fields[k].update(value=None,state='unknown',evidence_id=None,locator={},
                    reason='原始资料未提供可核对值；本人检查后保留未知，不形成已确认价格。')
                continue
            fields[k].update(value=request.POST.get(k+'_value','') or None,state=request.POST.get(k+'_state',''),
                reason=request.POST.get(k+'_reason',''))
            if fields[k]['state']=='unknown':fields[k].update(value=None,evidence_id=None,locator={})
            else:
                native=next(f for f in row['entry']['packet']['fields'] if f['key']==k)
                fields[k].update(evidence_id=native['evidence_id'],locator=copy.deepcopy(native['locator']))
        reason=request.POST.get('reason','');unresolved=request.POST.get('unresolved','')
        if request.POST.get('ordinary_checked')!='yes':
            return page(request,envelope,fields,'请本人声明已对照普通字段；程序不会替你确认。',400,reason,unresolved)
        result=save_review(request.user,row['id'],{'base_sha256':row['packet_sha256'],
            'expected_revision_id':envelope['token']['heads'][row['id']],
            'idempotency_key':envelope['key'],'fields':fields,
            'unresolved':[n.strip() for n in unresolved.splitlines() if n.strip()],
            'reason':reason,'human_checked':request.POST.get('human_checked')=='yes',
            'disposition':request.POST.get('disposition','review')})
        return render(request,'workbench/file_exception_saved.html',{'nav':'review_batch','row':row,
            'result':result,'file_url':reverse('workbench:file_review',args=[source_id])+'?'+urlencode({'worksheet':file['worksheet'],'method':envelope['method']})})
    except (IngestionError,ValueError,KeyError,TypeError) as exc:
        message=str(exc).removeprefix('file_review:')
        if isinstance(exc,IngestionError) and message.startswith('real_loop_'):
            from .real_review_views import ERRORS
            message=ERRORS.get(message.removeprefix('real_loop_'),'输入不完整，请检查异常字段与结论。')
            return page(request,envelope,fields,message,400,reason,unresolved)
        return render(request,'workbench/error.html',{'message':message+' 本次没有保存，请回文件页刷新后重试。'},status=409)

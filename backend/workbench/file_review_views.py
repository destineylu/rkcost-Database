"""One worksheet at a time, with a reviewable preview before any price writes."""
import json
import uuid
from pathlib import Path
from urllib.parse import quote
from django.core.exceptions import ValidationError
from django.http import FileResponse, JsonResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_GET
from backend.core.models import AuditEvent
from backend.ingestion.storage import IngestionError
from backend.pricing.file_review import (load_file, issues, initial_shared, preview, save_batch,
    sign, unsign, SHARED, METHODS, bulk_eligible,reviewed_source_gaps)
from backend.pricing.mapping import FIELDS
from backend.pricing.real_loop import position
from .real_review_views import readable_issues


@require_GET
def javascript(request):
    return FileResponse((Path(__file__).parent/'static/workbench/file-review.js').open('rb'),content_type='text/javascript')


def shared_rows(file, shared):
    choices=[{'id':str(p.id),'label':proof_label(p)} for p in file['proof_objects']]
    return [{'key':k,'label':label,**shared[k],'choices':choices} for k,label in SHARED.items()]


def proof_label(proof):
    name=proof.occurrence.original_path.replace('\\','/').rsplit('/',1)[-1]
    text=' '.join((proof.raw_text or '').split())
    return name+' · '+(text[:150] or '原文未提供')


def linked_background(file):
    """Prepare readable existing evidence; never create a human review decision."""
    contract=''.join(file['contract'].split())
    titles=[p for p in file['proof_objects'] if p.locator.get('kind')=='body'
        and '工程名称' in (p.raw_text or '') and contract in ''.join((p.raw_text or '').split())]
    headers=[p for p in file['proof_objects'] if p.occurrence_id==file['source'].id
        and p.locator.get('worksheet')==file['worksheet'] and '工程名称' in (p.raw_text or '')]
    stages={r['entry']['packet']['stage'] for r in file['rows']}
    path=file['source'].original_path.replace('\\','/')
    result={}
    if len(titles)==1:
        result['project_contract']={'value':file['contract'],'evidence_id':str(titles[0].id),
            'state':'needs_review','reason':'本人整体核对文件背景；工程名称依据已关联合同原文。',
            'proof':titles[0],'display':file['contract']}
    if len(headers)==1 and stages=={'contract_attachment_candidate'} and '/合同/附件' in path:
        result['stage']={'value':'contract_attachment_candidate','evidence_id':str(headers[0].id),
            'state':'needs_review','reason':'本人整体核对文件背景；合同清单附件候选分类来自来源目录及本清单表头，不认定已签最终合同价或结算价。',
            'proof':headers[0],'display':'合同清单附件中的原始价格（候选归属）'}
    return result


def background_rows(file,shared,linked):
    rows=shared_rows(file,shared)
    for row in rows:
        suggestion=linked.get(row['key'])
        row['linked']=bool(suggestion and row['value']==suggestion['value'] and row['evidence_id']==suggestion['evidence_id'])
        if row['linked']:
            proof=suggestion['proof']
            row.update(proof=proof,display=suggestion['display'],
                proof_filename=proof.occurrence.original_path.replace('\\','/').rsplit('/',1)[-1])
    return rows


def row_diagnostic(row):
    return {'id':row['id'],'exact':readable_issues(issues(row,'exact')),
        'cents':readable_issues(issues(row,'cents')),'status':row['status'],
        'gap_reviewed':reviewed_source_gaps(row['entry']['packet'],row['meta'])}


@require_http_methods(['GET','POST'])
@login_required
def review(request, source_id):
    try:
        file=load_file(request.user,source_id,request.GET.get('worksheet'))
    except IngestionError as exc:
        return render(request,'workbench/error.html',{'message':str(exc).removeprefix('file_review:')},status=409)
    shared=initial_shared(file);linked=linked_background(file)
    for k,item in linked.items():shared[k]={key:item[key] for key in ['value','state','evidence_id','reason']}
    selected=[];edits={};method=request.GET.get('method','exact')
    if method not in METHODS:method='exact'
    issue=None;status=200;reason='';unresolved='';checked=False;draft=None
    token=sign(file['token'])
    if request.method=='POST':
        try:
            if request.POST.get('action')=='commit':
                envelope=unsign(request.POST.get('preview_token',''))
                if envelope['request']['source_id']!=source_id: raise IngestionError('file_review:预览不属于该文件。')
                receipt=save_batch(request.user,envelope['request'],envelope['key'],request.POST.get('human_checked')=='yes')
                return redirect(reverse('workbench:file_review',args=[source_id])+'?worksheet='+quote(file['worksheet'])+'&receipt='+str(receipt.id))
            action=request.POST.get('action','')
            if action!='preview' and not action.startswith('exception:'): raise IngestionError('file_review:未知操作。')
            selected=request.POST.getlist('candidate_ids');edits=json.loads(request.POST.get('edits_json','{}'))
            method=request.POST.get('method','');reason=request.POST.get('reason','');unresolved=request.POST.get('unresolved','')
            token=request.POST.get('context_token','');context=unsign(token)
            for k in SHARED:
                state=request.POST.get(k+'_state','')
                shared[k]={'value':(request.POST.get(k+'_value','') or None) if state!='unknown' else None,
                    'state':state,'evidence_id':(request.POST.get(k+'_proof','') or None) if state!='unknown' else None,
                    'reason':request.POST.get(k+'_reason','')}
            checked=request.POST.get('background_checked')=='yes'
            # Old explicit shared-field forms remain supported. The compact form
            # binds exactly the displayed suggestion and requires the same human attestation.
            if request.POST.get('linked_background')=='yes':
                for k,item in linked.items():
                    if shared[k]['value']!=item['value'] or shared[k]['evidence_id']!=item['evidence_id']:
                        raise IngestionError('file_review:文件背景关联已变化，请重新打开核对；不自动替换人工看到的原文。')
                    shared[k]={key:item[key] for key in ['value','state','evidence_id','reason']}
                    if checked:shared[k]['state']='confirmed'
            if action.startswith('exception:'):
                from .file_exception_views import open_exception
                return open_exception(request,source_id,context,shared,method,checked,action.split(':',1)[1])
            draft=preview(request.user,source_id,context,shared,selected,edits,method,reason,
                [t.strip() for t in unresolved.splitlines() if t.strip()],checked)
            return render(request,'workbench/file_review_preview.html',{'nav':'review_batch','file':file,'draft':draft,
                'preview_token':sign({'request':draft,'key':str(uuid.uuid4())}),
                'file_exceptions':sum(bool(issues(r,method)) and not reviewed_source_gaps(r['entry']['packet'],r['meta']) for r in file['rows']),
                'gap_reviewed_count':sum(reviewed_source_gaps(r['entry']['packet'],r['meta']) for r in file['rows']),
                'shared':background_rows(file,shared,linked),'method_label':METHODS[method]})
        except (IngestionError,ValueError,TypeError,KeyError) as exc:
            issue=(str(exc).removeprefix('file_review:') if isinstance(exc,IngestionError) and str(exc).startswith('file_review:') else
                '本批0条保存；字段、证据或修订校验未通过：'+getattr(exc,'code','输入无效')+'。请重新打开或使用单条页核对。')
            status=409
    if method not in METHODS:method='exact'
    for row in file['rows']:
        row['gap_reviewed']=reviewed_source_gaps(row['entry']['packet'],row['meta'])
        row['status_label']={'AWAITING_HUMAN_REVIEW':'待本人核对','HUMAN_CONFIRMED':'已人工确认',
            'NEEDS_REVIEW':'已人工处理 · 资料待补','EXCLUDED':'已排除','NOT_PREPARED':'尚未准备','BLOCKED':'不可用'}.get(row['status'],row['status'])
        if row['gap_reviewed']:row['status_label']='人工核对已完成 · 原表缺项'
        row['exact_issues']=readable_issues(issues(row,'exact'));row['cents_issues']=readable_issues(issues(row,'cents'))
        row['issues']=row['cents_issues'] if method=='cents' else row['exact_issues']
        row['eligible']=bulk_eligible(row,method)
        row['selected']=row['status']=='HUMAN_CONFIRMED' or row['gap_reviewed'] or (row['id'] in selected and row['eligible'])
        row['cells']=[{'key':k,'label':v,'value':row['values'][k],
            'location':next(f['locator']['cell_range'] for f in row['entry']['packet']['fields'] if f['key']==k)} for k,v in FIELDS.items()]
        edit=edits.get(row['id'],{}) if isinstance(edits,dict) else {}
        row['edit_reason']=edit.get('reason','') if isinstance(edit,dict) else ''
        if isinstance(edit,dict) and isinstance(edit.get('values'),dict):
            for cell in row['cells']:cell['edit_value']=edit['values'].get(cell['key'],cell['value'])
        else:
            for cell in row['cells']:cell['edit_value']=cell['value']
    diagnostics=[row_diagnostic(r) for r in file['rows']]
    normal=sum(r['eligible'] for r in file['rows']);exceptions=sum(bool(r['issues']) and not r['gap_reviewed'] for r in file['rows'])
    receipt=None
    try:
        receipt=AuditEvent.objects.filter(id=request.GET.get('receipt'),actor=request.user,entity_id=file['source'].id,operation='price.file_review.confirm').first() if request.GET.get('receipt') else None
    except (ValueError,ValidationError):pass
    previous=AuditEvent.objects.filter(actor=request.user,entity_id=file['source'].id,operation='price.file_review.confirm',payload__worksheet=file['worksheet']).order_by('-created_at')
    return render(request,'workbench/file_review.html',{'nav':'review_batch','file':file,'fields':FIELDS,
        'shared':background_rows(file,shared,linked),'methods':METHODS.items(),'method':method,'normal':normal,'exceptions':exceptions,
        'issue':issue,'context_token':token,'reason':reason,'unresolved':unresolved,'checked':checked,
        'receipt':receipt,'previous':previous,'diagnostics':diagnostics,
        'gap_reviewed_count':sum(r['gap_reviewed'] for r in file['rows'])},status=status)


@require_GET
@login_required
def state(request,source_id):
    try:
        file=load_file(request.user,source_id,request.GET.get('worksheet'))
        return JsonResponse({'context_token':sign(file['token']),'confirmed':file['confirmed'],
            'rows':[{**row_diagnostic(r),'values':r['values']} for r in file['rows']]})
    except IngestionError as exc:
        return JsonResponse({'error':str(exc).removeprefix('file_review:')},status=409)

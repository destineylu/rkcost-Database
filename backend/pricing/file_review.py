"""File/worksheet UI adapter. All price writes use the existing row review service."""
import copy
import re
import uuid
from decimal import Decimal, ROUND_HALF_UP, localcontext
from django.core import signing
from django.db import transaction, IntegrityError, OperationalError
from django.db.models import F
from backend.core.models import AuditEvent, SourceOccurrence
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from .review_batch import progress, authorize
from .real_loop import save_review, check_baseline, position
from .drafts import current_draft, checked_snapshot
from .mapping import FIELDS, NUMERIC, decimal_capacity

SHARED = {'project_contract':'项目 / 合同归属','stage':'价格阶段',
    'zone_candidate':'适用工程 / 范围','tax_basis':'子目税口径','supply_mode':'子目供料方式',
    'currency':'币种','measurement_basis':'计量条件','business_date':'日期 / 价格时点'}
# These are existing publication/process prerequisites, not detected row fact conflicts.
# The first two require an explicit file attribution/version attestation at preview.
PROCESS_GAPS = {'contract_authority_pending','document_association_unconfirmed',
    'independent_review_missing','price_fields_not_reviewed','price_not_approved'}
GAP_LABELS={'T04-Q02':'脚手架未报价，原因未明', 'T04-Q03':'kg单位规范尚未核定',
    'T04-Q04':'规格描述疑似笔误，需补证'}
METHODS={'exact':'精确乘积一致', 'cents':'已核原表按分四舍五入（不改写原值）'}
SALT='frozen-file-human-review-v1'
CURRENCY_DEFAULT_REASON='按用户指定业务口径默认人民币（CNY）；原资料币种未说明，不伪装为原文已核对事实。'


def source_missing(packet,key,value):
    native=next((f for f in packet['fields'] if f['key']==key),None)
    return bool(packet['text_kind']=='original_saved_excel_cells' and native and
        not native['source_text'] and not value)


def reviewed_source_gaps(packet,meta):
    """Presentation only: a human finished reviewing a row whose source lacks facts.

    Does not make it eligible for bulk price confirmation or historical comparison.
    """
    from .real_loop import CORE_FIELDS
    if not meta or meta['actor_kind']!='human' or meta['status']!='NEEDS_REVIEW':return False
    missing=[k for k in CORE_FIELDS if source_missing(packet,k,meta['fields'][k]['value'])]
    return bool(missing) and all(meta['fields'][k]['state']=='confirmed' or
        (k in missing and meta['fields'][k]['state']=='unknown') for k in CORE_FIELDS)


def human_field_confirmed(row,key):
    meta=row['meta']
    if not meta or meta['actor_kind']!='human':return False
    field=meta['fields'][key];native=next((f for f in row['entry']['packet']['fields'] if f['key']==key),None)
    return bool(native and field['state']=='confirmed' and field['value'] and
        field['evidence_id']==native['evidence_id'] and field['locator']==native['locator'])


def fail(message): raise IngestionError('file_review:'+message)


def numeric_presentation(packet):
    """Explain insignificant native float tails; never round arbitrary business prices."""
    result={}
    for field in packet['fields']:
        if field['key'] not in NUMERIC:continue
        source=field['source_text'];candidate=field['candidate_text']
        if decimal_capacity(source)['state']!='scale_exceeds_10' or decimal_capacity(candidate)['state']!='fits_28_10':continue
        if not set(field['issues']).issubset({'numeric_token_difference','scale_exceeds_10'}):continue
        with localcontext() as context:
            context.prec=70
            value=Decimal(candidate);original=Decimal(source)
            if abs(original-value)>Decimal('0.0000000001') or original.quantize(Decimal(1).scaleb(value.as_tuple().exponent),rounding=ROUND_HALF_UP)!=value:continue
        result[field['key']]={'value':candidate,'source':source,
            'reason':'仅Excel浮点存储尾数：原词元 '+source+'；十进制核对值 '+candidate+'。原始单元格及候选不变，由本人核对后保存。'}
    return result


def load_file(actor, source_id, worksheet=None):
    batch=progress(actor)
    all_rows=[r for r in batch['rows'] if r['source_id']==source_id]
    if not all_rows: fail('该文件不属于当前冻结批次。')
    sheets=list(dict.fromkeys(r['entry']['packet']['row_locator'].get('worksheet') for r in all_rows if r['entry']))
    worksheet=worksheet or (sheets[0] if len(sheets)==1 else None)
    if not worksheet or worksheet not in sheets: fail('请指定真实Excel工作表。')
    rows=[r for r in all_rows if r['entry'] and r['entry']['packet']['row_locator'].get('worksheet')==worksheet]
    # An invisible member of this source cannot silently disappear from a file review.
    if any(not r['entry'] for r in all_rows): fail('该文件有不可回查的冻结候选，先单条核对。')
    if any(r['entry']['packet']['text_kind']!='original_saved_excel_cells' for r in rows): fail('此入口仅核对已有原生Excel清单。')
    if len({r['entry']['packet']['occurrence_id'] for r in rows})!=1 or len({r['contract_id'] for r in rows})!=1: fail('文件归属存在冲突。')
    rows.sort(key=lambda r:int(re.search(r'\d+',r['entry']['packet']['row_locator']['cell_range']).group()))
    common=None; proof_objects={};cache=set()
    for row in rows:
        row['values']={f['key']:f['source_text'] for f in row['entry']['packet']['fields']}
        row['numeric_presentation']=numeric_presentation(row['entry']['packet'])
        if row['meta']:
            row['values'].update({k:row['meta']['fields'][k]['value'] for k in FIELDS})
            proofs=check_baseline(actor,row['entry'],row['meta'],cache)
            ids={str(p.id) for p in proofs};common=ids if common is None else common & ids
            proof_objects.update({str(p.id):p for p in proofs})
        else: common=set()
        for k,item in row['numeric_presentation'].items():
            if row['values'][k]==item['source']:row['values'][k]=item['value']
        row['position']=position(row['entry']['packet']['row_locator'])
        row['row_number']=re.search(r'\d+',row['entry']['packet']['row_locator']['cell_range']).group()
    # Shared evidence must really be common and specific, not another row's price proof.
    proofs=[proof_objects[p] for p in sorted(common or ()) if proof_objects[p].locator['kind']!='file']
    source=rows[0]['entry']['proof'].occurrence
    token={'actor':actor.pk,'source_id':source_id,'worksheet':worksheet,
        'heads':{r['id']:str(r['revision'].id) if r['revision'] else None for r in rows},
        'packets':{r['id']:r['packet_sha256'] for r in rows}}
    return {'rows':rows,'total':len(rows),'source':source,'filename':rows[0]['filename'],'worksheet':worksheet,'sheets':sheets,
        'contract':rows[0]['contract_name'],'proof_objects':proofs,'token':token,
        'confirmed':sum(r['status']=='HUMAN_CONFIRMED' for r in rows)}


def issues(row, method='exact', edits=None):
    packet=row['entry']['packet']; values={**row['values'],**(edits or {})}; found=[]
    if row['status'] in ['HUMAN_CONFIRMED','EXCLUDED']:return []
    if row['status'] not in ['AWAITING_HUMAN_REVIEW','NEEDS_REVIEW']:found.append('尚未准备或基线异常')
    if row['meta']:
        for k,label,expected in [('source_file','来源文件',row['entry']['proof'].occurrence.original_path),
            ('original_position','原始位置',position(packet['row_locator']))]:
            if row['meta']['fields'][k]['value']!=expected:found.append(label+'缺失或与原资料不一致，需单独核对')
    for gap in packet['gaps']:
        if gap=='T04-Q04' and human_field_confirmed(row,'specification'):continue
        if gap=='T04-Q03' and human_field_confirmed(row,'unit_raw'):continue
        if gap not in PROCESS_GAPS: found.append(GAP_LABELS.get(gap,gap))
    for f in packet['fields']:
        field_issues=[v for v in f['issues'] if not (f['key'] in row['numeric_presentation'] and v in ['numeric_token_difference','scale_exceeds_10'])]
        if human_field_confirmed(row,f['key']) and (f['key'] not in NUMERIC or decimal_capacity(values[f['key']])['state']=='fits_28_10'):
            field_issues=[i for i in field_issues if i=='unit_price_unknown']
        if field_issues: found.append(f['label']+'：'+'、'.join(field_issues))
        if not f['evidence_id'] or not f['locator']: found.append(f['label']+'缺原始证据')
        if not isinstance(values[f['key']],str) or not values[f['key']].strip(): found.append(f['label']+'未知')
    if values['unit_raw']!=row['values']['unit_raw']: found.append('单位改动需单条核对，不能批量覆盖单位冲突')
    if all(decimal_capacity(values[k])['state']=='fits_28_10' for k in NUMERIC):
        with localcontext() as context:
            context.prec=70
            product=Decimal(values['quantity_raw'])*Decimal(values['unit_price_raw'])
            expected=product.quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if method=='cents' else product
            if expected!=Decimal(values['amount_raw']): found.append('金额复算不符：数量×单价='+str(product)+'；原金额='+values['amount_raw'])
    else: found.append('数值未知或格式 / 精度不可确认')
    return list(dict.fromkeys(found))


def bulk_eligible(row,method='exact'):
    return row['status'] in ['AWAITING_HUMAN_REVIEW','NEEDS_REVIEW'] and not issues(row,method)


def price_fields(row):
    fields=copy.deepcopy(row['meta']['fields'])
    for k,item in row['numeric_presentation'].items():
        if fields[k]['value']==item['source']:fields[k].update(value=item['value'],reason=item['reason'])
    if fields['currency']['value'] is None:fields['currency']['reason']=fields['currency']['reason'] or CURRENCY_DEFAULT_REASON
    return fields


def review_notes(row):
    notes=list(row['meta']['unresolved'])
    remaining=[i for f in row['entry']['packet']['fields'] for i in f['issues']
        if f['key'] not in row['numeric_presentation'] or i not in ['numeric_token_difference','scale_exceeds_10']]
    if row['numeric_presentation'] and not any(i in ['numeric_token_difference','scale_exceeds_10'] for i in remaining):
        notes=[n for n in notes if n!='存在数字词元或精度差异，必须本人核对，不自动舍入。']
    return notes


def initial_shared(file):
    return {k:{'value':file['contract'] if k=='project_contract' else file['rows'][0]['entry']['packet']['stage'] if k=='stage' else None,
        'state':'needs_review' if k in ['project_contract','stage'] else 'unknown','evidence_id':None,
        'reason':CURRENCY_DEFAULT_REASON if k=='currency' else ''} for k in SHARED}


def preview(actor, source_id, token, shared, selected, edits, method, reason, unresolved, background_checked):
    if method not in METHODS: fail('请选择明确的金额复算口径。')
    if background_checked is not True: fail('请本人核对文件/工作表、合同附件身份、归属和执行版本，并确认共享条件只覆盖所选行。')
    if not isinstance(reason,str) or not reason.strip() or len(reason)>5000: fail('请填写本次文件核对结论。')
    if not isinstance(unresolved,list) or len(unresolved)>50 or any(not isinstance(v,str) or not v.strip() or len(v)>5000 for v in unresolved): fail('未决问题格式无效。')
    file=load_file(actor,source_id,token.get('worksheet'))
    if token!=file['token']: fail('候选、原文或修订已变化，请重新打开文件页面。')
    if not isinstance(selected,list) or not selected or len(selected)!=len(set(selected)) or any(k not in token['heads'] for k in selected): fail('请选择当前文件内的候选，不能跨文件提交。')
    if not isinstance(edits,dict) or any(k not in selected for k in edits): fail('修改只能属于本次所选子目。')
    if not isinstance(shared,dict) or set(shared)!=set(SHARED): fail('共享字段不完整。')
    byid={str(p.id):p for p in file['proof_objects']}
    for k,item in shared.items():
        if not isinstance(item,dict) or set(item)!={'value','state','evidence_id','reason'}: fail('共享判断格式无效。')
        if not isinstance(item['reason'],str) or len(item['reason'])>5000: fail('共享说明过长或无效。')
        if item['state'] not in ['confirmed','unknown']: fail('共享条件未核定；请确认或明确保持未知。')
        if item['state']=='unknown':
            if item['value'] is not None or item['evidence_id'] is not None: fail('未知项不得填写推测值或证据。')
        elif not isinstance(item['value'],str) or not item['value'].strip() or len(item['value'])>5000 or item['evidence_id'] not in byid or not item['reason'].strip(): fail(SHARED[k]+'需要明确值、共同原始证据和依据说明。')
    if any(shared[k]['state']!='confirmed' for k in ['project_contract','stage']): fail('合同归属和价格阶段未确定，不可批量确认；可使用单条页保存NEEDS_REVIEW。')
    if shared['project_contract']['value']!=file['contract']: fail('合同名称与当前候选归属不一致；请单条核对归属，不能在批量页改挂合同。')
    plans=[];skipped=[]
    for row in file['rows']:
        if row['id'] not in selected: continue
        if row['status'] in ['HUMAN_CONFIRMED','EXCLUDED']:
            skipped.append({'id':row['id'],'reasons':['已人工确认或排除，无需重复保存']});continue
        edit=edits.get(row['id'],{'values':{},'reason':''})
        if not isinstance(edit,dict) or set(edit)!={'values','reason'} or not isinstance(edit['values'],dict) or any(k not in FIELDS for k in edit['values']) or any(not isinstance(v,str) or len(v)>5000 for v in edit['values'].values()) or not isinstance(edit['reason'],str) or len(edit['reason'])>5000: fail('子目修改格式无效。')
        changes={k:v for k,v in edit['values'].items() if v!=row['values'][k]}
        if changes and not edit['reason'].strip(): fail(row['id']+'修改后需要填写理由。')
        blocked=issues(row,method,changes)
        if blocked:
            skipped.append({'id':row['id'],'reasons':blocked});continue
        fields=price_fields(row)
        for k,item in shared.items():
            fields[k]={**item,'locator':copy.deepcopy(byid[item['evidence_id']].locator) if item['evidence_id'] else {}}
        for k in ['source_file','original_position',*FIELDS]:
            fields[k]['state']='confirmed'
            if k in changes: fields[k].update(value=changes[k],reason=edit['reason'])
        notes=[n for n in review_notes(row) if n!='合同及附件归属、执行版本、价格阶段需本人核对。']
        plans.append({'id':row['id'],'fields':fields,'unresolved':list(dict.fromkeys(notes+unresolved)),
            'before':{f['key']:f['source_text'] for f in row['entry']['packet']['fields']},
            'changes':{**{k:v['value'] for k,v in row['numeric_presentation'].items()},**changes},
            'change_reason':edit['reason'] or '仅存储尾数展示整理；原词元保留，核对值须由本人确认。'})
    return {'source_id':source_id,'token':token,'shared':shared,'selected':selected,'edits':edits,
        'method':method,'reason':reason,'unresolved':unresolved,'background_checked':True,
        'plans':plans,'skipped':skipped,'total':file['total'],'confirmed':file['confirmed']}


def save_batch(actor, request, key, human_checked):
    authorize(actor)
    if human_checked is not True: fail('请本人核对预览并勾选最终声明。')
    key=uuid.UUID(key); digest=canonical_digest(request)
    receipt_key=uuid.uuid5(uuid.NAMESPACE_URL,'file-review:'+str(actor.pk)+':'+str(key))
    try:
        with transaction.atomic():
            # Revalidate source membership/evidence even on a retry.
            file=load_file(actor,request['source_id'],request['token']['worksheet'])
            SourceOccurrence.objects.select_for_update().get(pk=file['source'].id)
            # Same local source lock already used by the row service (SQLite writer lock).
            SourceOccurrence.objects.filter(pk=file['source'].id).update(registry_id=F('registry_id'))
            old=AuditEvent.objects.filter(idempotency_key=receipt_key).first()
            if old:
                if old.actor_id!=actor.pk or old.operation!='price.file_review.confirm' or old.payload['request_sha256']!=digest: fail('重复提交编号对应另一份内容。')
                heads=file['token']['heads']
                if any(heads.get(r['id'])!=r['revision_id'] for r in old.payload['results']): fail('保存后又有新修订，请重新核对。')
                return old
            fresh=preview(actor,**{k:request[k] for k in ['source_id','token','shared','selected','edits','method','reason','unresolved','background_checked']})
            if fresh!=request: fail('预览内容已变化，请重新预览。')
            if not fresh['plans']: fail('准备确认0条；异常项请在原单条页核对。')
            results=[]
            for plan in fresh['plans']:
                row=next(r for r in file['rows'] if r['id']==plan['id'])
                try:
                    result=save_review(actor,plan['id'],{'base_sha256':row['packet_sha256'],
                        'expected_revision_id':request['token']['heads'][plan['id']],
                        'idempotency_key':str(uuid.uuid5(key,plan['id'])),'fields':plan['fields'],
                        'unresolved':plan['unresolved'],'reason':request['reason']+'\n文件级核对编号：'+str(key)+'；金额核对：'+METHODS[request['method']],
                        'human_checked':True})
                except IngestionError as exc:
                    fail(plan['id']+'未保存：'+exc.code+'；整批回滚，其他所选项也未保存。')
                results.append({'id':plan['id'],'revision_id':str(result.id),'status':result.snapshot['real_review']['status']})
            return AuditEvent.objects.create(actor=actor,operation='price.file_review.confirm',entity_type='SourceOccurrence',
                entity_id=file['source'].id,idempotency_key=receipt_key,
                payload={'request_sha256':digest,'source_id':request['source_id'],'worksheet':request['token']['worksheet'],
                    'shared':request['shared'],'method':request['method'],'reason':request['reason'],
                    'selected':request['selected'],'results':results,'skipped':request['skipped'],
                    'total':file['total'],'before_confirmed':file['confirmed']})
    except (IntegrityError,OperationalError): fail('本批未保存；数据库忙或修订已变化，请重新打开。')


def sign(value): return signing.dumps(value,salt=SALT,compress=True)


def unsign(value):
    try: return signing.loads(value,salt=SALT,max_age=86400)
    except signing.BadSignature: fail('页面或预览已过期 / 无效，请重新打开。')

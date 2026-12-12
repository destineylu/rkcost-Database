"""Evidence-backed staging and authorized promotion into the existing supplier ledger."""
import json,re,uuid
from pathlib import Path
from collections import Counter
from datetime import date
from decimal import Decimal
from django.db import transaction
from django.core.exceptions import ObjectDoesNotExist,PermissionDenied,ValidationError
from backend.core.models import AuditEvent
from backend.core.validation import canonical_digest
from backend.core.publication_policy import fresh_actor
from .models import (BusinessMasterCandidate,BusinessMasterDecision,Supplier,SupplierProject,SupplierContract,ContractAdjustment,SupplierQuoteSource,SupplierChangeLog)
from .services import supplier_scope

def require(actor,permission='suppliers.review_business_master'):
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm(permission) or supplier_scope(actor) is not None:raise PermissionDenied('需要内部业务主数据审核权限')
    return actor

def latest(candidate):return candidate.decisions.order_by('-created_at','-id').first()

@transaction.atomic
def decide(actor,candidate_id,*,outcome,data,reason,expected_decision,idempotency_key):
    actor=require(actor);candidate=BusinessMasterCandidate.objects.select_for_update().get(pk=candidate_id)
    from backend.workbench.pending_scope import require_candidate
    require_candidate(actor,candidate,data=data)
    if candidate.snapshot_sha256!=canonical_digest(candidate.payload):raise ValidationError('原始候选快照损坏')
    token=uuid.UUID(str(idempotency_key));digest=canonical_digest({'candidate':str(candidate.pk),'outcome':outcome,'data':data,'reason':reason})
    prior=BusinessMasterDecision.objects.filter(idempotency_key=token).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.data.get('_request_sha256')!=digest:raise ValidationError('重复操作标识冲突')
        return prior
    head=latest(candidate)
    if (str(head.pk) if head else '')!=(expected_decision or ''):raise ValidationError('审核材料已有新版本，请重新打开')
    if head and head.outcome=='confirmed':raise ValidationError('已确认候选不可重复入账，请在原台账维护或追加有依据更正')
    if outcome not in ('proposed','technical','confirmed','returned') or len(reason.strip())<8:raise ValidationError('需选择结论并填写至少8字依据')
    supplier=None;contract=None;data=dict(data)
    if outcome=='confirmed':
        evidence=data.get('evidence_reference','').strip()
        if len(evidence)<8 or not candidate.payload.get('sources'):raise ValidationError('业务确认必须引用本资料包的原始证据及具体位置')
        selected=data.get('evidence_path','')
        if selected not in {s['path'] for s in candidate.payload['sources']}:raise ValidationError('依据必须来自当前资料包')
        name=data.get('supplier_name','').strip()
        if not 2<=len(name)<=200 or any(x in name for x in ['未知供应商','待定供应商','测试供应商']):raise ValidationError('需要核实后的真实供应商名称')
        if data.get('supplier_id'):
            supplier=Supplier.objects.get(pk=data['supplier_id'])
            if supplier.name!=name and data.get('alias_confirmed')!='yes':raise ValidationError('不同名称归并必须人工明确确认同一身份')
        else:
            existing=Supplier.objects.filter(name=name)
            if existing.exists():raise ValidationError('同名供应商已存在，请明确选择已有档案，不自动合并')
            supplier=Supplier(supplier_code='BUS-'+uuid.uuid4().hex[:14],name=name,unified_credit_code=data.get('credit_code','').strip(),notes='业务审核依据：'+evidence)
            supplier.full_clean();supplier.save()
        if candidate.kind=='contract':
            number=data.get('contract_number','').strip();project_name=data.get('project_name','').strip();title=data.get('title','').strip()
            is_adjustment=data.get('record_kind')=='adjustment'
            is_existing=data.get('record_kind')=='existing'
            if not number or len(number)>120 or (not is_adjustment and not is_existing and (not project_name or len(project_name)>250 or not title or len(title)>250)):raise ValidationError('需核实合同编号、标题和项目名称')
            signed=date.fromisoformat(data.get('signed_date',''));amount=Decimal(data.get('amount',''))
            if not amount.is_finite() or (not is_adjustment and amount<0) or amount.as_tuple().exponent < -2:raise ValidationError('主合同金额应非负，补充协议可有据增减；金额最多两位小数')
            if is_existing:
                if data.get('same_contract_confirmed')!='yes':raise ValidationError('关联原台账必须人工明确确认是同一合同身份')
                contract=SupplierContract.objects.get(pk=data.get('existing_contract_id'),record_state='verified')
                if contract.supplier_id!=supplier.pk or contract.contract_number!=number or contract.signed_date!=signed or contract.base_amount!=amount:raise ValidationError('来源关联与原合同身份、供应商、日期或金额不一致，不能覆盖')
                project=contract.project
                if project_name and project_name!=project.name:raise ValidationError('所填项目与原主合同不一致')
            elif is_adjustment:
                contract=SupplierContract.objects.get(pk=data.get('parent_contract_id'),record_state='verified')
                if contract.supplier_id!=supplier.pk:raise ValidationError('补充协议供应商必须与原主合同一致')
                project=contract.project
                adjustment=ContractAdjustment(contract=contract,adjustment_number=number,effective_date=signed,amount_delta=amount,record_state='verified',evidence_reference=evidence,notes=reason)
                adjustment.full_clean();adjustment.save();data['adjustment_id']=str(adjustment.pk)
            elif data.get('project_id'):
                project=SupplierProject.objects.get(pk=data['project_id'])
                if project.name!=project_name:raise ValidationError('项目名称与所选现有项目不符')
            else:
                if SupplierProject.objects.filter(name=project_name).exists():raise ValidationError('同名项目已存在，请明确选择原项目')
                project=SupplierProject.objects.create(project_code='BUS-'+uuid.uuid4().hex[:14],name=project_name)
            if not is_adjustment and not is_existing:
                if SupplierContract.objects.filter(contract_number=number).exists():raise ValidationError('合同编号已登记；请核对原台账，禁止覆盖')
                contract=SupplierContract(contract_number=number,title=title,supplier=supplier,project=project,signed_date=signed,base_amount=amount,record_state='verified',evidence_reference=evidence,notes='原始候选：'+str(candidate.pk)+'；'+reason)
                contract.full_clean();contract.save()
            for source in candidate.payload['sources']:
                if source.get('native_id'):
                    link=SupplierQuoteSource(excel_source_id='NATIVE:'+source['native_id'],supplier=supplier,project=project,contract=contract,confirmation_state='confirmed',notes='业务确认来源归属；价格未批准')
                    existing_link=SupplierQuoteSource.objects.filter(excel_source_id=link.excel_source_id).first()
                    if existing_link:
                        if existing_link.contract_id==contract.pk and existing_link.supplier_id==supplier.pk and existing_link.confirmation_state=='confirmed':continue
                        raise ValidationError('来源已有台账归属，需要独立更正，禁止覆盖')
                    link.full_clean();link.save()
        SupplierChangeLog.objects.create(actor=actor,action='business_candidate_confirm',object_type='SupplierContract' if contract else 'Supplier',object_id=contract.pk if contract else supplier.pk,snapshot={'candidate_id':str(candidate.pk),'reason':reason,'data':data})
    data['_request_sha256']=digest
    result=BusinessMasterDecision.objects.create(candidate=candidate,actor=actor,outcome=outcome,data=data,reason=reason,supplier=supplier,contract=contract,idempotency_key=token)
    AuditEvent.objects.create(actor=actor,operation='business.master.'+outcome,entity_type='BusinessMasterCandidate',entity_id=candidate.pk,idempotency_key=token,payload={'decision':str(result.pk),'snapshot_sha256':candidate.snapshot_sha256,'request_sha256':digest,'price_approval':False})
    return result

AUTO_RULE='AUTO-MASTER-1'
# The owner's own companies appear in every contract; they are never the supplier.
OWNER=re.compile('融科|联想')
FRAGMENT=re.compile('鉴于|拟邀请|你方|我方|发包人|承包人|甲方|乙方|致：|致:')
MIN_AMOUNT=Decimal('1000')
# A bank in a contract is the payee's account bank, never the contractor.
BANK=re.compile('银行')
# Account numbers, seal marks and brackets glued to the front of a name by the text extraction.
NAME_NOISE=re.compile(r'^(?:[\s\d:：、,，.;；()（）\[\]【】]|盖章)+')

def clean_name(value):
    return NAME_NOISE.sub('',value).strip()

NOT_SUPPLIER='不是供应商：业主自身或付款银行，自动排除'

def not_supplier(candidate):
    """A supplier-name candidate that is the owner's own company or a bank: nobody needs to look at it."""
    name=clean_name(candidate.payload.get('name') or candidate.title)
    return candidate.kind=='supplier' and bool(OWNER.search(name) or BANK.search(name))

def supplier_names(payload):
    """Supplier names in the saved observations, cleaned, without the owner and banks; first-seen order."""
    found={}
    for value,item in values(payload,'supplier_names').items():
        name=clean_name(value)
        if name and not OWNER.search(name) and not BANK.search(name):found.setdefault(name,item)
    return found

def from_sheet(observation):
    return isinstance(observation,dict) and str(observation.get('method','')).startswith('NATIVE_')

def values(payload,key):
    found={}
    for item in payload.get(key) or []:
        value=str(item.get('value') if isinstance(item,dict) else item).strip()
        if value:found.setdefault(value,item if isinstance(item,dict) else {})
    return found

def parse_date(text):
    match=re.fullmatch(r'(\d{4})\s*[年\-/.]\s*(\d{1,2})\s*[月\-/.]\s*(\d{1,2})\s*日?',text.strip())
    if not match:return None
    try:return date(int(match[1]),int(match[2]),int(match[3]))
    except ValueError:return None

def auto_plan(candidate):
    """(decision data, None) when every fact has one value and nothing in the ledger disagrees; else (None, the problem)."""
    payload=candidate.payload;paths={s.get('path') for s in payload.get('sources') or []}
    if candidate.kind=='supplier':
        name=payload.get('name','').strip();supplier=Supplier.objects.filter(name=name).first()
        if not_supplier(candidate):return None,NOT_SUPPLIER
        if not supplier:return None,'供应商身份需人工确认：资料里的名称可能是业主、租户或句子片段'
        source=next((o.get('source_path') for o in payload.get('observations') or [] if o.get('source_path') in paths),None)
        if not source:return None,'找不到名称所在的原文件'
        return {'supplier_name':name,'supplier_id':str(supplier.pk),'evidence_path':source,'evidence_reference':Path(source).name+' 中的供应商名称'},None
    names=supplier_names(payload)
    codes,dates=values(payload,'contract_codes'),values(payload,'dates')
    # A total in a quote sheet is often one part of the contract; only the contract text can give its amount.
    amounts=values({'amounts':[o for o in payload.get('amounts') or [] if not from_sheet(o)]},'amounts')
    if len(names)!=1:return None,'供应商名称有%d个，需人工选定'%len(names) if names else '资料中没有识别到供应商'
    name=next(iter(names))
    if FRAGMENT.search(name) or not 4<=len(name)<=60:return None,'供应商名称像句子片段：'+name[:30]
    if not amounts and payload.get('amounts'):return None,'合同正文中没有识别到金额（报价表合计不能直接当合同金额）'
    for label,found in (('合同编号',codes),('合同金额',amounts),('签订日期',dates)):
        if len(found)!=1:return None,'%s有%d个，需人工选定'%(label,len(found)) if found else '资料中没有识别到'+label
    number=next(iter(codes));signed=parse_date(next(iter(dates)))
    try:amount=Decimal(next(iter(amounts)).replace(',',''))
    except ArithmeticError:return None,'合同金额无法识别'
    if signed is None:return None,'签订日期格式无法识别'
    if amount<MIN_AMOUNT:return None,'合同金额只有%s元，疑似识别错误'%amount
    observation=amounts[next(iter(amounts))];source=observation.get('source_path')
    if source not in paths:return None,'找不到金额所在的原文件'
    locator=observation.get('locator') or {}
    data={'supplier_name':name,'contract_number':number,'title':candidate.title[:250],'project_name':(payload.get('package','').split('::')[-1] or candidate.title)[:250],
          'signed_date':signed.isoformat(),'amount':str(amount),'evidence_path':source,'evidence_reference':(Path(source).name+' '+str(locator.get('block') or locator.get('kind') or '')).strip()}
    supplier=Supplier.objects.filter(name=name).first()
    if supplier:data['supplier_id']=str(supplier.pk)
    existing=SupplierContract.objects.filter(contract_number=number).first()
    if existing:
        if existing.supplier_id!=(supplier.pk if supplier else None) or existing.signed_date!=signed or existing.base_amount!=amount or existing.record_state!='verified':
            return None,'合同编号%s已登记，但供应商、日期或金额不一致'%number
        data.update(record_kind='existing',existing_contract_id=str(existing.pk),same_contract_confirmed='yes',project_name='')
    else:
        project=SupplierProject.objects.filter(name=data['project_name']).first()
        if project:data['project_id']=str(project.pk)
    return data,None

# Package prefix of the retired duplicate folder 融科\融科; its files are byte-identical copies of 融科2025-2026合同成本.
RETIRED_COPY='\\融科\\融科::'

def copy_key(candidate):
    """Candidates built from exactly the same files are one contract package; a supplier is one name."""
    if candidate.kind=='supplier':return ('supplier',(candidate.payload.get('name') or candidate.title).strip())
    shas=frozenset(s.get('sha256') for s in candidate.payload.get('sources') or [] if isinstance(s,dict) and s.get('sha256'))
    return ('contract',shas) if shas else ('candidate',candidate.pk)

def settled_copies():
    """Ids of undecided candidates that need nobody: a copy was already handled, or another copy stands for them."""
    groups={}
    handled=set(BusinessMasterDecision.objects.values_list('candidate_id',flat=True))
    handled|=set(BusinessMasterCandidate.objects.filter(historical_contracts__decided_by__isnull=False).values_list('pk',flat=True))
    for candidate in BusinessMasterCandidate.objects.only('id','kind','title','payload','created_at'):
        groups.setdefault(copy_key(candidate),[]).append(candidate)
    hidden=set()
    for members in groups.values():
        if len(members)<2:continue
        if any(m.pk in handled for m in members):
            # Reviewed once is reviewed for every copy of the same files.
            hidden.update(m.pk for m in members if m.pk not in handled)
            continue
        keep=min(members,key=lambda m:(RETIRED_COPY in m.payload.get('package',''),m.created_at,str(m.pk)))
        hidden.update(m.pk for m in members if m.pk!=keep.pk)
    return hidden

def pending_candidates(actor=None):
    # A candidate whose historical contract a person already confirmed or excluded (as a whole) is not pending,
    # and neither is a copy of a package that was handled or is listed once already.
    from backend.workbench.pending_scope import candidates,actor_now
    return candidates(actor or actor_now(),BusinessMasterCandidate.objects.filter(decisions__isnull=True).exclude(historical_contracts__decided_by__isnull=False)
                      .exclude(pk__in=settled_copies()).order_by('kind','title'))

def auto_confirm(actor):
    """Confirms every pending candidate whose facts are unambiguous; returns (confirmed, problems by candidate id)."""
    actor=require(actor);confirmed=0;problems={}
    # Contracts first: a supplier named by a confirmed contract can then be matched by its exact name.
    for candidate in sorted(pending_candidates(actor),key=lambda c:c.kind!='contract'):
        if not_supplier(candidate):
            try:
                decide(actor,candidate.pk,outcome='returned',data={},expected_decision='',idempotency_key=uuid.uuid4(),
                       reason='自动排除：名称是业主自身或付款银行，不是供应商（'+AUTO_RULE+'）')
                continue
            except (ValidationError,ObjectDoesNotExist):pass
        data,problem=auto_plan(candidate)
        if problem:problems[candidate.pk]=problem;continue
        data['auto_rule']=AUTO_RULE
        try:
            decide(actor,candidate.pk,outcome='confirmed',data=data,expected_decision='',idempotency_key=uuid.uuid4(),
                   reason='自动确认：供应商、合同编号、金额、日期各只有一个值，与现有台账无冲突（'+AUTO_RULE+'）')
            confirmed+=1
        except (ValidationError,ObjectDoesNotExist) as exc:
            problems[candidate.pk]='自动确认未通过：'+'；'.join(getattr(exc,'messages',[str(exc)]))[:120]
    return confirmed,problems

def scaled_amount(observation):
    try:value=Decimal(str(observation.get('value','')).replace(',','').replace('，','').replace('．','.'))
    except ArithmeticError:return None
    return value*10000 if observation.get('scale')=='万元' else value

def propose(candidate):
    """The most likely value of each contract fact from the saved observations, for a person to check."""
    payload=candidate.payload
    def ranked(key,keep,clean=str.strip):
        counts=Counter()
        for o in payload.get(key) or []:
            value=clean(str(o.get('value') if isinstance(o,dict) else o))
            if value and keep(value):
                # Text read from a saved document counts more than a file-name or binary hint.
                counts[value]+=1 if isinstance(o,dict) and 'UNVERIFIED' in str(o.get('method','')) else 2
        return [v for v,_ in counts.most_common()]
    names=ranked('supplier_names',lambda v:not OWNER.search(v) and not BANK.search(v) and not FRAGMENT.search(v) and 4<=len(v)<=60,clean_name)
    codes=ranked('contract_codes',lambda v:True)
    codes=[c for c in codes if c in candidate.title]+[c for c in codes if c not in candidate.title]
    if not codes:
        found=re.search(r'RK[-－—][A-Z]{1,3}[-－—][A-Z]{1,4}[-－—]\d{4}[-－—]\d{2,4}(?:[-－—]\d{1,2})?',candidate.title)
        codes=[found[0]] if found else []
    amounts=Counter();amount_source={};sheet_only=set()
    for o in payload.get('amounts') or []:
        value=scaled_amount(o) if isinstance(o,dict) else None
        if value is not None and value>=MIN_AMOUNT:
            # Contract text outranks any number of quote-sheet totals.
            amounts[value]+=1 if from_sheet(o) else 1000;amount_source.setdefault(value,o.get('source_path'))
            if from_sheet(o):sheet_only.add(value)
    sheet_only-={v for v in amounts if amounts[v]>=1000}
    dates=[d for d in (parse_date(v) for v in ranked('dates',lambda v:True)) if d]
    amount=amounts.most_common(1)[0][0] if amounts else None
    paths=[s.get('path') for s in payload.get('sources') or [] if s.get('path')]
    evidence=amount_source.get(amount) if amount is not None else None
    evidence=evidence if evidence in paths else (paths[0] if paths else '')
    result={'supplier_name':names[0] if names else '','contract_number':codes[0] if codes else '','amount':format(amount.normalize(),'f') if amount is not None else '',
            'signed_date':dates[0].isoformat() if dates else '','title':candidate.title[:250],
            'project_name':(payload.get('package','').split('::')[-1] or candidate.title)[:250],'evidence_path':evidence,
            'amount_basis':'' if amount is None else ('报价表合计，需核对是否为合同总价' if amount in sheet_only else '合同正文'),
            'folder':payload.get('package','').split('::')[-1].rpartition('/')[0],
            'other_suppliers':names[1:4],'other_amounts':[format(a.normalize(),'f') for a,_ in amounts.most_common(4)[1:]],'files':paths[:6]}
    result['complete']=all(result[k] for k in ('supplier_name','contract_number','amount','signed_date','evidence_path'))
    return result

def confirm_checked(actor,candidate_id,values,note):
    """A person's confirmation of one candidate after checking the originals, with their corrections."""
    candidate=BusinessMasterCandidate.objects.get(pk=candidate_id)
    if latest(candidate):raise ValidationError('该候选已有处理记录，请打开逐条处理')
    name=values.get('supplier_name','').strip();number=values.get('contract_number','').strip()
    data={k:str(values.get(k,'')).strip() for k in ('supplier_name','contract_number','title','project_name','signed_date','amount','evidence_path')}
    supplier=Supplier.objects.filter(name=name).first()
    if supplier:data['supplier_id']=str(supplier.pk)
    existing=SupplierContract.objects.filter(contract_number=number).first()
    if existing:
        data.update(record_kind='existing',existing_contract_id=str(existing.pk),same_contract_confirmed='yes',project_name='')
    else:
        project=SupplierProject.objects.filter(name=data['project_name']).first()
        if project:data['project_id']=str(project.pk)
    data['evidence_reference']=Path(data['evidence_path']).name+'（待处理列表人工核对）'
    data['confirmed_from']='pending_list'
    return decide(actor,candidate.pk,outcome='confirmed',data=data,expected_decision='',idempotency_key=uuid.uuid4(),
                  reason=('已核对原件后确认：'+note.strip())[:500] if note.strip() else '已核对原件后在待处理列表中确认')

def return_checked(actor,candidate_id,note):
    candidate=BusinessMasterCandidate.objects.get(pk=candidate_id)
    head=latest(candidate)
    return decide(actor,candidate.pk,outcome='returned',data={},expected_decision=str(head.pk) if head else '',idempotency_key=uuid.uuid4(),
                  reason=('暂不入台账：'+(note.strip() or '资料不足或不是合同资料，待补充原件'))[:500])

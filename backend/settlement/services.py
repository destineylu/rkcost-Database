"""Formal, evidence-backed workflow on the original T05 Registry objects.

Hypothesis/demo services remain unchanged. Calculated drafts do not constitute
approval; independent append-only decisions freeze each original snapshot.
"""
import copy,uuid
from decimal import Decimal,localcontext,ROUND_HALF_UP,ROUND_HALF_EVEN
from datetime import date
from pathlib import Path
from django.db import transaction
from django.db.models import F
from django.core.exceptions import ValidationError,PermissionDenied
from django.conf import settings
from backend.core.models import (ContractVersion,RuleVersion,RequestSnapshot,WorkOrder,SettlementDraft,SettlementLine,BusinessAction,PricePublication,Evidence,SourceGrant)
from backend.core.validation import canonical_digest
from backend.core.publication_policy import fresh_actor,evidence_use_blockers
from backend.pricing.contract_release import actor_for,check_contract,usable_publication,money,text,audit
from backend.suppliers.services import supplier_scope,scoped_suppliers
from backend.ingestion.storage import LocalStorage,IngestionError

WORK_SCHEMA='RONGKE-WORK-ORDER-v1';SETTLEMENT_SCHEMA='RONGKE-SETTLEMENT-v1';RULE_SCHEMA='RONGKE-FRAMEWORK-RULE-v1'
ROUNDINGS={'ROUND_HALF_UP':ROUND_HALF_UP,'ROUND_HALF_EVEN':ROUND_HALF_EVEN}
WORK_BASE_KEYS={'schema','owner_id','project_name','rule_id','rule_sha256','agreement_sha256','lines','data_sha256','reason','simulated_business','supersedes_id'}
WORK_OPTIONAL_KEYS={'repair','supplementary'}
REPAIR_FIELDS=(('building','楼座',45),('location','维修位置',200),('description','维修描述',1200),('reporter','提报人',100))

def next_work_key():
    """Next free settlement/work-order number such as NO.019; numbers already used are never reused."""
    import re
    used=[int(m.group(1)) for key in WorkOrder.objects.values_list('key',flat=True) if (m:=re.fullmatch(r'NO\.(\d+)',key))]
    return 'NO.%03d'%(max(used,default=0)+1)

def clean_repair(repair):
    """Repair report facts (building, location, description, reporter); None when nothing was given."""
    if not repair:return None
    result={}
    for field,label,limit in REPAIR_FIELDS:
        value=str(repair.get(field,'') or '').strip()
        if len(value)>limit:raise ValidationError(label+'过长')
        result[field]=value
    if not any(result.values()):return None
    return result

def actions(kind,identity):return BusinessAction.objects.filter(target_kind=kind,target_id=identity).order_by('sequence')

def state(kind,identity):
    event=actions(kind,identity).last()
    return event.action if event else 'legacy_unprocessed'

def require_access(actor,contract,permission='core.view_business_settlement'):
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm(permission):raise PermissionDenied('结算业务权限不足')
    if not contract.supplier_contract_id or not scoped_suppliers(actor).filter(pk=contract.supplier_contract.supplier_id).exists():raise PermissionDenied('供应商范围不允许访问该协议')
    from backend.workbench import document_access
    if document_access.enabled():
        from backend.workbench.document_business import require_contract
        require_contract(actor,contract.pk)
    elif not SourceGrant.objects.filter(user=actor,occurrence=contract.primary_evidence.occurrence,revoked_at__isnull=True).exists():
        raise PermissionDenied('缺少该合同原件明确访问授权')
    return actor

def chain_head(kind,identity):
    events=list(actions(kind,identity));last=''
    for index,event in enumerate(events,1):
        if event.sequence!=index or event.previous_sha256!=last or event.payload_sha256!=canonical_digest(event.payload):raise ValidationError('审批历史链损坏')
        last=canonical_digest({'id':str(event.pk),'actor':event.actor_id,'action':event.action,'reason':event.reason,'payload':event.payload_sha256,'previous':last})
    return events[-1] if events else None,last

def agreement_status(contract):
    head,_=chain_head('agreement',contract.pk)
    if not head:return 'active' if contract.authority_state=='confirmed' and contract.applicability_confirmed else 'pending'
    if head.payload.get('contract_sha256')!=canonical_digest(contract.snapshot) or head.action not in ('active','suspended','terminated'):raise ValidationError('协议状态链与本版本不符')
    return head.action

@transaction.atomic
def change_agreement_status(actor,contract_id,*,action,reason,expected_state,idempotency_key):
    actor=actor_for(actor,'core.confirm_contract_authority');contract=ContractVersion.objects.select_for_update().get(pk=contract_id);_lock_contract(contract)
    require_access(actor,contract,'core.confirm_contract_authority')
    if not SourceGrant.objects.filter(user=actor,occurrence=contract.primary_evidence.occurrence,can_review=True,revoked_at__isnull=True).exists():raise PermissionDenied('协议状态操作需要明确原件审核授权')
    explicit_proof(actor,contract,contract.primary_evidence_id)
    if ContractVersion.objects.filter(cluster=contract.cluster,version__gt=contract.version).exists():raise ValidationError('旧协议版本仅供归档，不修改当前状态')
    prior=BusinessAction.objects.filter(idempotency_key=idempotency_key).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.target_id!=contract.pk or prior.action!=action or prior.reason!=reason:raise ValidationError('状态操作标识冲突')
        return prior
    current=agreement_status(contract)
    if expected_state!=current or action not in ('active','suspended','terminated') or action==current or current=='terminated':raise ValidationError('协议状态已变化或不允许本次转换；已终止版本不能原地重启')
    return append(actor,'agreement',contract,action,reason,{'contract_sha256':canonical_digest(contract.snapshot),'previous_derived_state':current},idempotency_key,expected_state=current if actions('agreement',contract.pk).exists() else None)

def append(actor,kind,obj,action,reason,payload,token=None,expected_state=None):
    reason=text(reason,'操作依据',8);token=uuid.UUID(str(token)) if token else uuid.uuid4()
    request={'target':str(obj.pk),'kind':kind,'action':action,'reason':reason,'payload':payload}
    prior=BusinessAction.objects.filter(idempotency_key=token).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.payload.get('request_sha256')!=canonical_digest(request):raise ValidationError('重复操作标识用于不同业务')
        return prior
    head,previous=chain_head(kind,obj.pk)
    if expected_state is not None and (head.action if head else 'legacy_unprocessed')!=expected_state:raise ValidationError('业务状态已变化，请重开')
    data={**copy.deepcopy(payload),'request_sha256':canonical_digest(request)}
    event=BusinessAction.objects.create(target_kind=kind,target_id=obj.pk,sequence=(head.sequence+1 if head else 1),actor=actor,action=action,reason=reason,payload=data,payload_sha256=canonical_digest(data),previous_sha256=previous,idempotency_key=token)
    audit(actor,'business.'+kind+'.'+action,obj,{'decision_id':str(event.pk),'payload_sha256':event.payload_sha256})
    return event

def _lock_contract(contract):
    from backend.core.models import CaseCluster
    CaseCluster.objects.select_for_update().get(pk=contract.cluster_id)
    CaseCluster.objects.filter(pk=contract.cluster_id).update(name=F('name'))

def explicit_proof(actor,contract,proof_id,verified_assets=None):
    proof=Evidence.objects.get(pk=proof_id)
    blockers=evidence_use_blockers(proof.pk,contract.pk,actor,prefix='business_proof')
    if blockers:raise ValidationError('依据不可用：'+','.join(blockers))
    asset=proof.occurrence.asset
    cache=verified_assets if verified_assets is not None else set()
    if asset.pk not in cache:
        with LocalStorage(Path(settings.WORKBENCH_ROOT)/'evidence').open_verified(asset.storage_key,asset.sha256,asset.size_bytes):pass
        cache.add(asset.pk)
    return proof

@transaction.atomic
def propose_rule(actor,contract_id,*,tax_mode,tax_rate,measurement_basis,rounding,rate_factor,fixed_adjustment,scope,evidence_id,reason,idempotency_key):
    actor=actor_for(actor,'core.confirm_framework_terms');contract=ContractVersion.objects.get(pk=contract_id);_lock_contract(contract);check_contract(actor,contract)
    if contract.cluster.kind!='framework':raise ValidationError('所选合同不是框架协议')
    if tax_mode not in ('included','add') or rounding not in ROUNDINGS:raise ValidationError('需明确税费、逐行舍入规则')
    rate=money(tax_rate);factor=money(rate_factor);adjustment=money(fixed_adjustment)
    if not 0<=rate<=100 or factor<=0 or adjustment.as_tuple().exponent < -2 or tax_mode=='included' and rate!=0:raise ValidationError('税率、单价调整系数、每工单固定调整金额无效；已含税应明确另计税率0')
    proof=explicit_proof(actor,contract,evidence_id)
    definition={'schema':RULE_SCHEMA,'creator_id':actor.pk,'tax_mode':tax_mode,'tax_rate':format(rate,'f'),'measurement_basis':text(measurement_basis,'计量规则',6,100),
        'rounding':rounding,'rounding_scope':'EACH_LINE_CENTS_THEN_TAX_CENTS','rate_factor':format(factor,'f'),'fixed_adjustment':format(adjustment,'f'),
        'scope':text(scope,'适用工程范围',8),'evidence_id':str(proof.pk),'contract_sha256':canonical_digest(contract.snapshot),'adjustment_basis':text(reason,'调整与税费依据（无调整也须说明）',8)}
    prior=BusinessAction.objects.filter(idempotency_key=idempotency_key).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.payload.get('definition')!=definition:raise ValidationError('规则提交标识冲突')
        return RuleVersion.objects.get(pk=prior.target_id)
    last=RuleVersion.objects.filter(contract=contract).order_by('-version').first()
    rule=RuleVersion.objects.create(contract=contract,version=(last.version+1 if last else 1),evidence=proof,state='draft',definition=definition,sha256=canonical_digest(definition))
    append(actor,'rule',rule,'proposed',reason,{'definition':definition},idempotency_key);return rule

@transaction.atomic
def approve_rule(actor,rule_id,*,reason,idempotency_key):
    actor=actor_for(actor,'core.confirm_framework_terms');draft=RuleVersion.objects.select_for_update().get(pk=rule_id);_lock_contract(draft.contract);check_contract(actor,draft.contract)
    prior=BusinessAction.objects.filter(idempotency_key=idempotency_key).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.action!='approved' or prior.payload.get('draft_rule_id')!=str(draft.pk) or prior.reason!=reason:raise ValidationError('审批操作标识冲突')
        return RuleVersion.objects.get(pk=prior.target_id)
    if draft.definition.get('schema')!=RULE_SCHEMA or draft.sha256!=canonical_digest(draft.definition) or state('rule',draft.pk)!='proposed':raise ValidationError('规则不是待确认完整版本')
    if draft.definition['creator_id']==actor.pk:raise ValidationError('规则确认人员必须与提议人员不同')
    explicit_proof(actor,draft.contract,draft.evidence_id)
    last=RuleVersion.objects.filter(contract=draft.contract).order_by('-version').first()
    if last.pk!=draft.pk:raise ValidationError('已有更新规则版本，不能确认旧提议')
    rule=RuleVersion.objects.create(contract=draft.contract,version=last.version+1,evidence=draft.evidence,state='approved',definition=draft.definition,sha256=draft.sha256,approver=actor)
    append(actor,'rule',rule,'approved',reason,{'draft_rule_id':str(draft.pk),'rule_sha256':rule.sha256},idempotency_key)
    append(actor,'rule',draft,'confirmed_as_version',reason,{'approved_rule_id':str(rule.pk)},expected_state='proposed');return rule

def check_rule(actor,rule,work_date=None):
    if rule.state!='approved' or rule.definition.get('schema')!=RULE_SCHEMA or canonical_digest(rule.definition)!=rule.sha256 or state('rule',rule.pk)!='approved':raise ValidationError('规则未通过独立业务确认')
    approver=fresh_actor(rule.approver)
    if rule.definition['creator_id']==rule.approver_id or not approver or not approver.has_perm('core.confirm_framework_terms'):raise ValidationError('规则审批身份无效')
    if rule.definition['contract_sha256']!=canonical_digest(rule.contract.snapshot):raise ValidationError('规则合同版本变化')
    check_contract(actor,rule.contract,review=False,work_date=work_date);explicit_proof(actor,rule.contract,rule.evidence_id)
    latest=RuleVersion.objects.filter(contract=rule.contract,state='approved').order_by('-version').first()
    if latest.pk!=rule.pk:raise ValidationError('请使用最新已确认规则，不自动套用旧规则')

def normalize_lines(actor,agreement,rule,raw_lines,work_date):
    if not isinstance(raw_lines,list) or not 1<=len(raw_lines)<=500:raise ValidationError('工单明细为1至500条')
    result=[];verified_assets=set();unit_source_cache={}
    for position,raw in enumerate(raw_lines,1):
        pub=PricePublication.objects.select_related('price__line__contract','price__primary_evidence__occurrence__asset').get(pk=raw['publication_id'])
        if pub.price.line.contract_id!=agreement.pk or not usable_publication(actor,pub,settlement=True,work_date=work_date,verified_assets=verified_assets,unit_source_cache=unit_source_cache):raise ValidationError('只能选择该有效协议中明确批准结算用途的单价')
        qty=money(raw['quantity']);name=text(raw['name'],'工程名称',1,200);specification=text(raw.get('specification','') or '原清单未载规格','规格',1,1200)
        if qty<=0:raise ValidationError('实际工程量必须正数；零工程量应走明确零量证据流程，不当作缺值0')
        if raw['unit'] not in (pub.price.unit_raw,pub.price.unit_id):raise ValidationError('工单单位与协议不符，不自动进行计量换算')
        expected='included' if rule.definition['tax_mode']=='included' else 'excluded'
        if pub.price.tax_basis!=expected or pub.price.measurement_basis!=rule.definition['measurement_basis']:raise ValidationError('协议价格税费或计量口径与规则不一致')
        proof=explicit_proof(actor,agreement,raw['measurement_evidence_id'],verified_assets)
        check_measurement(proof,format(qty,'f'),raw['unit'],pub.price.unit_id,pub.price.unit_raw)
        category=raw.get('category','other')
        from backend.quotation.models import DISCIPLINES
        if category not in dict(DISCIPLINES):raise ValidationError('工程类别无效')
        result.append({'position':position,'name':name,'specification':specification,'unit':raw['unit'],'quantity':format(qty,'f'),
            'publication_id':str(pub.pk),'price_revision_id':str(pub.price_id),'published_price_sha256':pub.approved_snapshot_sha256,'unit_price':pub.price.unit_price_raw,
            'measurement_evidence_id':str(proof.pk),'measurement_evidence_sha256':proof.occurrence.asset.sha256,
            'category':category,'upload_evidence':copy.deepcopy(raw.get('upload_evidence',{}))})
    ids=[r['measurement_evidence_id'] for r in result]
    if len(set(ids))!=len(ids):raise ValidationError('同一计量原件行不能在同一工单重复计价')
    return result

def normalize_supplementary(actor,agreement,raw_lines,offset=0):
    """Items outside the agreement price list: priced by hand, always flagged, and need an extra independent review."""
    if not raw_lines:return []
    if not isinstance(raw_lines,list) or len(raw_lines)>100:raise ValidationError('协议外补充行最多100条')
    from backend.quotation.models import DISCIPLINES
    verified_assets=set();result=[]
    for index,raw in enumerate(raw_lines,1):
        name=text(raw.get('name',''),'协议外补充项目名称',1,200);specification=text(raw.get('specification','') or '未载规格','协议外补充规格',1,1200)
        unit=text(raw.get('unit',''),'协议外补充计量单位',1,20)
        qty=money(raw['quantity']);rate=money(raw['unit_price'])
        if qty<=0:raise ValidationError('协议外补充工程量必须为正数')
        if rate<=0:raise ValidationError('协议外补充单价必须为正数；无报价依据的项目不得补充')
        reason=text(raw.get('reason',''),'协议外补充理由及报价依据',8,600)
        category=raw.get('category','other')
        if category not in dict(DISCIPLINES):raise ValidationError('工程类别无效')
        proof=explicit_proof(actor,agreement,raw['measurement_evidence_id'],verified_assets)
        check_supplementary_measurement(proof,format(qty,'f'),unit)
        result.append({'position':offset+index,'supplementary':True,'name':name,'specification':specification,'unit':unit,'quantity':format(qty,'f'),'unit_price':format(rate,'f'),
            'reason':reason,'measurement_evidence_id':str(proof.pk),'measurement_evidence_sha256':proof.occurrence.asset.sha256,'category':category,
            'upload_evidence':copy.deepcopy(raw.get('upload_evidence',{}))})
    ids=[r['measurement_evidence_id'] for r in result]
    if len(set(ids))!=len(ids):raise ValidationError('同一计量原件行不能在同一工单重复计价')
    return result

def check_supplementary_measurement(proof,quantity,unit):
    if proof.extraction_method not in ('native_work_quantity_upload','site_measurement_attestation','controlled_measurement_allocation'):raise ValidationError('工程量依据须为已登记的实际计量附件')
    fields=proof.raw_observation.get('fields',{});recorded=fields.get('quantity')
    if recorded in (None,'') or Decimal(str(recorded))!=Decimal(quantity):raise ValidationError('协议外补充数量与所引用工程量原件不一致')
    if str(fields.get('unit',''))!=unit:raise ValidationError('协议外补充计量单位与工程量附件不一致，不自动换算')

def check_measurement(proof,quantity,unit,canonical_unit,original_unit):
    from backend.workbench.pdf_formal_publication import UNIT_ALIASES
    if proof.extraction_method not in ('native_work_quantity_upload','site_measurement_attestation','controlled_measurement_allocation'):raise ValidationError('工程量依据须为已登记的实际计量附件，不能用合同单价或合同权威依据代替现场工程量记录')
    from .controls import check_allocation
    if isinstance(proof,Evidence):check_allocation(proof)
    fields=proof.raw_observation.get('fields',{})
    recorded=fields.get('quantity')
    if recorded in (None,'') or Decimal(str(recorded))!=Decimal(quantity):raise ValidationError('本次数量与所引用工程量原件不一致；修订数量应附新的实际计量依据')
    aliases=UNIT_ALIASES.get(canonical_unit,{canonical_unit})
    if fields.get('unit') not in aliases or unit not in aliases|{canonical_unit}:raise ValidationError('工程量附件与本次单价单位不一致，不自动换算')
    if canonical_unit=='item' and fields.get('unit') not in {original_unit,canonical_unit}:raise ValidationError('项、个等业务单位不能仅凭同一规范代码相互替代')

def validate_work_order(work):
    data=work.source_snapshot
    if not WORK_BASE_KEYS<=set(data) or set(data)-WORK_BASE_KEYS-WORK_OPTIONAL_KEYS:raise ValidationError('工单快照结构错误')
    if data['owner_id']!=work.owner_id or data['agreement_sha256']!=canonical_digest(work.agreement.snapshot) or not (data['lines'] or data.get('supplementary')):raise ValidationError('工单身份、协议或清单不一致')
    original=dict(data);digest=original.pop('data_sha256')
    if digest!=canonical_digest(original):raise ValidationError('工单内容指纹错误')
    if not work.work_date or work.work_date_state!='confirmed':raise ValidationError('工单实际日期未确认')
    rule=RuleVersion.objects.get(pk=data['rule_id'])
    if rule.contract_id!=work.agreement_id or rule.sha256!=data['rule_sha256'] or rule.state!='approved' or rule.definition.get('schema')!=RULE_SCHEMA or canonical_digest(rule.definition)!=rule.sha256:raise ValidationError('工单规则未确认或不属于本协议')
    for index,line in enumerate(data['lines'],1):
        pub=PricePublication.objects.select_related('price__line').get(pk=line['publication_id'])
        if line['position']!=index or pub.price.line.contract_id!=work.agreement_id or str(pub.price_id)!=line['price_revision_id'] or pub.approved_scope.get('framework_settlement') is not True or pub.approved_snapshot_sha256!=line['published_price_sha256'] or pub.price.unit_price_raw!=line['unit_price']:raise ValidationError('工单明细与正式批准协议单价不符')
        if Decimal(line['quantity'])<=0 or line['unit'] not in (pub.price.unit_raw,pub.price.unit_id):raise ValidationError('工单数量或计量单位不一致')
        proof=Evidence.objects.get(pk=line['measurement_evidence_id'])
        check_measurement(proof,line['quantity'],line['unit'],pub.price.unit_id,pub.price.unit_raw)
    for line in data.get('supplementary',[]):
        if Decimal(line['quantity'])<=0 or Decimal(line['unit_price'])<=0 or line.get('supplementary') is not True:raise ValidationError('协议外补充行数量或单价无效')
        check_supplementary_measurement(Evidence.objects.get(pk=line['measurement_evidence_id']),line['quantity'],line['unit'])

@transaction.atomic
def create_work_order(actor,agreement_id,rule_id,*,key,project_name,work_date,lines,reason,idempotency_key,supersedes_id=None,simulated_business=False,repair=None,supplementary=None):
    actor=actor_for(actor,'core.submit_work_order');agreement=ContractVersion.objects.get(pk=agreement_id);_lock_contract(agreement);require_access(actor,agreement,'core.submit_work_order')
    rule=RuleVersion.objects.get(pk=rule_id,contract=agreement)
    simulated_business=bool(simulated_business or agreement.snapshot.get('simulation_only') or getattr(settings,'BUSINESS_SIMULATION_ONLY',False))
    observed=date.fromisoformat(work_date)
    check_rule(actor,rule,observed)
    if not agreement.validity_from<=observed<=agreement.validity_to:raise ValidationError('工单日期超出协议有效期')
    reason=text(reason,'工程量及附件依据',8);project_name=text(project_name,'工程项目',1,200)
    key=text(key,'工单编号',1,200) if str(key or '').strip() else next_work_key()
    repair=clean_repair(repair)
    normalized=normalize_lines(actor,agreement,rule,lines,observed) if lines else []
    extra=normalize_supplementary(actor,agreement,supplementary,offset=len(normalized))
    if not normalized and not extra:raise ValidationError('工单明细为1至500条')
    evidence_ids={r['measurement_evidence_id'] for r in normalized+extra}
    for previous_work in WorkOrder.objects.filter(agreement__cluster=agreement.cluster,source_snapshot__schema=WORK_SCHEMA).exclude(key=key):
        if WorkOrder.objects.filter(supersedes=previous_work).exists() or state('work_order',previous_work.pk) in ('returned','withdrawn'):continue
        if evidence_ids & {r['measurement_evidence_id'] for r in previous_work.source_snapshot['lines']+previous_work.source_snapshot.get('supplementary',[])}:raise ValidationError('本计量附件已有其他有效工单采用，禁止重复结算同一原件行')
    request={'agreement':str(agreement.pk),'rule':str(rule.pk),'key':key,'project':project_name,'work_date':work_date,'lines':normalized,'reason':reason,'supersedes':str(supersedes_id) if supersedes_id else None,'simulated':bool(simulated_business),'repair':repair,'supplementary':extra}
    prior=BusinessAction.objects.filter(idempotency_key=idempotency_key).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.payload.get('creation_sha256')!=canonical_digest(request):raise ValidationError('工单操作标识冲突')
        return WorkOrder.objects.get(pk=prior.target_id)
    last=WorkOrder.objects.filter(key=key).order_by('-revision').first()
    if last:
        if str(last.pk)!=(str(supersedes_id) if supersedes_id else '') or last.owner_id!=actor.pk or last.agreement.cluster_id!=agreement.cluster_id:raise ValidationError('工单编号已存在，需要选择本人原工单进行有依据修订')
        if state('work_order',last.pk) not in ('returned','withdrawn','quantity_accepted'):raise ValidationError('原工单尚不能修订，先撤回或由审核退回')
    elif supersedes_id:raise ValidationError('指定被更正工单与编号不符')
    snap={'schema':WORK_SCHEMA,'owner_id':actor.pk,'project_name':project_name,'rule_id':str(rule.pk),'rule_sha256':rule.sha256,'agreement_sha256':canonical_digest(agreement.snapshot),
        'lines':normalized,'reason':reason,'simulated_business':bool(simulated_business),'supersedes_id':str(last.pk) if last else None}
    if repair:snap['repair']=repair
    if extra:snap['supplementary']=extra
    snap['data_sha256']=canonical_digest(snap)
    request_snapshot=RequestSnapshot.objects.create(revision=1,actor=actor,intent='framework_draft',raw_description=project_name,quantity_state='unknown',agreement_version=agreement,work_date=observed,work_date_state='confirmed')
    work=WorkOrder.objects.create(key=key,revision=(last.revision+1 if last else 1),supersedes=last,agreement=agreement,request=request_snapshot,owner=actor,
        work_date=observed,work_date_state='confirmed',source_snapshot=snap,scope={'description':rule.definition['scope']})
    append(actor,'work_order',work,'draft',reason,{'creation_sha256':canonical_digest(request),'work_sha256':snap['data_sha256']},idempotency_key)
    return work

def current_work(work):
    if WorkOrder.objects.filter(supersedes=work).exists():raise ValidationError('工单已有新版本；旧版仅供追溯')
    validate_work_order(work)

@transaction.atomic
def transition_work(actor,work_id,*,action,reason,idempotency_key,expected_state):
    work=WorkOrder.objects.select_for_update().get(pk=work_id);_lock_contract(work.agreement)
    permission='core.review_work_quantity' if action in ('quantity_accepted','returned') else 'core.confirm_framework_terms' if action=='supplement_approved' else 'core.submit_work_order'
    actor=actor_for(actor,permission);require_access(actor,work.agreement,permission);current_work(work)
    prior=BusinessAction.objects.filter(idempotency_key=idempotency_key).first()
    if prior:
        if prior.target_id!=work.pk or prior.actor_id!=actor.pk or prior.action!=action or prior.reason!=reason:raise ValidationError('工单操作标识冲突')
        return prior
    present=state('work_order',work.pk)
    if present!=expected_state:raise ValidationError('工单状态已变化')
    if action=='submitted':
        if actor.pk!=work.owner_id or present!='draft':raise ValidationError('只有填报人可提交本人草稿')
        check_rule(actor,RuleVersion.objects.get(pk=work.source_snapshot['rule_id']),work.work_date)
        normalize_lines(actor,work.agreement,RuleVersion.objects.get(pk=work.source_snapshot['rule_id']),work.source_snapshot['lines'],work.work_date) if work.source_snapshot['lines'] else None
    elif action=='supplement_approved':
        if not work.source_snapshot.get('supplementary'):raise ValidationError('本工单没有协议外补充行，无需额外审核')
        if actor.pk==work.owner_id or present!='submitted':raise ValidationError('协议外补充额外审核需要不同于填报人的授权人员及已提交工单')
    elif action=='quantity_accepted':
        has_extra=bool(work.source_snapshot.get('supplementary'))
        # One reviewer who also holds the framework-terms permission checks the supplementary rows and the
        # quantities in one pass; the work order is not handed to a second person to look at again.
        combined=has_extra and present=='submitted' and actor.has_perm('core.confirm_framework_terms')
        if actor.pk==work.owner_id or (present!=('supplement_approved' if has_extra else 'submitted') and not combined):raise ValidationError('工程量审核需要不同于填报人的授权审核人及已提交工单；含协议外补充行的工单须由有协议条款确认权限的审核人一并审核')
        normalize_lines(actor,work.agreement,RuleVersion.objects.get(pk=work.source_snapshot['rule_id']),work.source_snapshot['lines'],work.work_date) if work.source_snapshot['lines'] else None
        if combined:
            append(actor,'work_order',work,'supplement_approved',reason,{'work_sha256':work.source_snapshot['data_sha256'],'combined_with_quantity':True},uuid.uuid4(),expected_state=present)
            present='supplement_approved'
    elif action=='returned':
        if actor.pk==work.owner_id or present not in ('submitted','supplement_approved','quantity_accepted'):raise ValidationError('只有独立审核人可退回已提交或已核量工单')
        if any(state('settlement',d.pk)=='approved' for d in work.settlementdraft_set.all()):raise ValidationError('已有批准结算，应建立更正工单，不撤销原批准事实')
    elif action=='withdrawn':
        if actor.pk!=work.owner_id or present not in ('draft','submitted'):raise ValidationError('只能由本人在工程量确认前撤回')
    else:raise ValidationError('工单状态操作无效')
    return append(actor,'work_order',work,action,reason,{'work_sha256':work.source_snapshot['data_sha256']},idempotency_key,expected_state=present)

def calculate_snapshot(work,rule):
    d=rule.definition;rounding=ROUNDINGS[d['rounding']];rows=[];categories={}
    with localcontext() as context:
        context.prec=70
        for line in work.source_snapshot['lines']:
            quantity=Decimal(line['quantity']);rate=Decimal(line['unit_price']);factor=Decimal(d['rate_factor'])
            adjusted=rate*factor;amount=(quantity*adjusted).quantize(Decimal('.01'),rounding=rounding)
            rows.append({**line,'rate_factor':d['rate_factor'],'adjusted_unit_price':format(adjusted,'f'),'amount':format(amount,'.2f')})
            categories[line['category']]=categories.get(line['category'],Decimal(0))+amount
        extra_total=Decimal(0)
        for line in work.source_snapshot.get('supplementary',[]):
            amount=(Decimal(line['quantity'])*Decimal(line['unit_price'])).quantize(Decimal('.01'),rounding=rounding)
            rows.append({**line,'rate_factor':'1','adjusted_unit_price':line['unit_price'],'amount':format(amount,'.2f')})
            categories[line['category']]=categories.get(line['category'],Decimal(0))+amount;extra_total+=amount
        net=sum((Decimal(r['amount']) for r in rows),Decimal(0));adjustment=Decimal(d['fixed_adjustment']);base=net+adjustment
        tax=(base*Decimal(d['tax_rate'])/100).quantize(Decimal('.01'),rounding=rounding) if d['tax_mode']=='add' else Decimal('0.00')
        total=base+tax
        if base<0 or total<0 or total>=Decimal('1e18'):raise ValidationError('结算总金额超出允许范围或调整后为负')
    result={'schema':SETTLEMENT_SCHEMA,'work_order_id':str(work.pk),'work_order_revision':work.revision,'work_order_sha256':work.source_snapshot['data_sha256'],
        'agreement_id':str(work.agreement_id),'agreement_sha256':canonical_digest(work.agreement.snapshot),'rule_id':str(rule.pk),'rule_sha256':rule.sha256,
        'supplier_contract_id':str(work.agreement.supplier_contract_id),'supplier_id':str(work.agreement.supplier_contract.supplier_id),
        'rows':rows,'category_totals':{k:format(v,'.2f') for k,v in categories.items()},'net':format(net,'.2f'),'fixed_adjustment':format(adjustment,'.2f'),
        'tax':format(tax,'.2f'),'total':format(total,'.2f'),'tax_mode':d['tax_mode'],'tax_rate':d['tax_rate'],'rounding':d['rounding'],
        'simulated_business':work.source_snapshot['simulated_business'],'approval_state_at_calculation':'CALCULATED_NOT_APPROVED'}
    if work.source_snapshot.get('supplementary'):result['supplementary_total']=format(extra_total,'.2f')
    result['snapshot_sha256']=canonical_digest(result);return result

def validate_settlement(draft):
    if draft.snapshot.get('schema')!=SETTLEMENT_SCHEMA or draft.rule_id is None:raise ValidationError('仅受控正式结算服务可写入计算金额；旧不完整草稿继续保持未知')
    validate_work_order(draft.work_order)
    if not actions('work_order',draft.work_order_id).filter(action='quantity_accepted').exists():raise ValidationError('没有独立工程量审核记录，不能形成计算版本')
    if draft.snapshot!=calculate_snapshot(draft.work_order,draft.rule) or draft.total_value!=Decimal(draft.snapshot['total']) or draft.readiness!='calculated_pending_review':raise ValidationError('结算快照、规则、工程量或总金额不一致')

def validate_settlement_line(line):
    if line.draft.snapshot.get('schema')!=SETTLEMENT_SCHEMA:raise ValidationError('旧待核清单不允许直接写入计算金额')
    rows=line.draft.snapshot['rows']
    if not 1<=line.position<=len(rows):raise ValidationError('结算清单位置不符')
    expected=rows[line.position-1]
    if str(line.price_id or '')!=expected.get('price_revision_id','') or line.amount_value!=Decimal(expected['amount']) or line.measurement_record!=expected:raise ValidationError('结算行与冻结快照不一致')

@transaction.atomic
def calculate(actor,work_id,*,reason,idempotency_key):
    actor=actor_for(actor,'core.submit_work_order');work=WorkOrder.objects.select_for_update().get(pk=work_id);_lock_contract(work.agreement);require_access(actor,work.agreement,'core.submit_work_order');current_work(work)
    if work.owner_id!=actor.pk or state('work_order',work.pk)!='quantity_accepted':raise ValidationError('需本人工单已通过独立工程量审核')
    prior=BusinessAction.objects.filter(idempotency_key=idempotency_key).first()
    if prior:
        if prior.actor_id!=actor.pk or prior.action!='calculated' or prior.payload.get('work_order_id')!=str(work.pk) or prior.reason!=reason:raise ValidationError('核算操作标识冲突')
        return SettlementDraft.objects.get(pk=prior.target_id)
    rule=RuleVersion.objects.get(pk=work.source_snapshot['rule_id']);check_rule(actor,rule,work.work_date)
    if work.source_snapshot['lines']:normalize_lines(actor,work.agreement,rule,work.source_snapshot['lines'],work.work_date)
    last=SettlementDraft.objects.filter(work_order=work).order_by('-revision').first()
    if last and state('settlement',last.pk) not in ('returned','withdrawn'):raise ValidationError('已有进行中或批准结算，禁止重复生成')
    snapshot=calculate_snapshot(work,rule)
    draft=SettlementDraft.objects.create(work_order=work,revision=(last.revision+1 if last else 1),rule=rule,snapshot=snapshot,total_value=Decimal(snapshot['total']),readiness='calculated_pending_review')
    for row in snapshot['rows']:
        request=RequestSnapshot.objects.create(revision=1,actor=actor,intent='framework_draft',raw_description=row['name'],quantity_raw=row['quantity'],quantity_value=Decimal(row['quantity']),quantity_state='provided_unconfirmed',
            unit_raw=row['unit'],agreement_version=work.agreement,work_date=work.work_date,work_date_state='confirmed')
        SettlementLine.objects.create(draft=draft,position=row['position'],request=request,price_id=row.get('price_revision_id'),measurement_record=row,derivation={'schema':SETTLEMENT_SCHEMA,'rule_sha256':rule.sha256,'rounding':rule.definition['rounding']},amount_value=Decimal(row['amount']))
    append(actor,'settlement',draft,'calculated',reason,{'snapshot_sha256':snapshot['snapshot_sha256'],'work_order_id':str(work.pk)},idempotency_key)
    return draft

def validate_current(actor,draft):
    current_work(draft.work_order);validate_settlement(draft);check_rule(actor,draft.rule,draft.work_order.work_date)
    if SettlementDraft.objects.filter(work_order=draft.work_order,revision__gt=draft.revision).exists():raise ValidationError('结算已有新版本')
    if state('work_order',draft.work_order_id)!='quantity_accepted':raise ValidationError('工单工程量已退回，结算不可审核')
    if draft.work_order.source_snapshot['lines']:normalize_lines(actor,draft.work_order.agreement,draft.rule,draft.work_order.source_snapshot['lines'],draft.work_order.work_date)
    lines=list(draft.settlementline_set.order_by('position'))
    if len(lines)!=len(draft.snapshot['rows']):raise ValidationError('结算行数与快照不符')
    for line in lines:validate_settlement_line(line)

@transaction.atomic
def decide_settlement(actor,draft_id,*,action,reason,snapshot_hash,idempotency_key,expected_state):
    draft=SettlementDraft.objects.select_for_update().get(pk=draft_id);_lock_contract(draft.work_order.agreement)
    permission='core.approve_settlement' if action=='approved' else 'core.submit_work_order' if action=='withdrawn' else 'core.review_settlement'
    # The approver is the one person who looks at a calculated settlement, so may also send it back.
    if action=='returned' and fresh_actor(actor) and fresh_actor(actor).has_perm('core.approve_settlement'):permission='core.approve_settlement'
    actor=actor_for(actor,permission);require_access(actor,draft.work_order.agreement,permission)
    prior=BusinessAction.objects.filter(idempotency_key=idempotency_key).first()
    if prior:
        if prior.target_id!=draft.pk or prior.actor_id!=actor.pk or prior.action!=action or prior.reason!=reason or prior.payload.get('snapshot_sha256')!=snapshot_hash:raise ValidationError('结算审批操作标识冲突')
        return prior
    validate_current(actor,draft)
    if snapshot_hash!=draft.snapshot['snapshot_sha256']:raise ValidationError('结算材料变化')
    head=state('settlement',draft.pk)
    if head!=expected_state:raise ValidationError('结算状态已变化')
    owner=draft.work_order.owner_id
    quantity_event=actions('work_order',draft.work_order_id).filter(action='quantity_accepted').last()
    extra_event=actions('work_order',draft.work_order_id).filter(action='supplement_approved').last()
    if action=='reviewed':
        if head!='calculated' or actor.pk in (owner,quantity_event.actor_id):raise ValidationError('结算复核人需独立于填报人及工程量审核人')
        if extra_event and actor.pk==extra_event.actor_id:raise ValidationError('结算复核人需独立于协议外补充额外审核人')
    elif action=='approved':
        # The amount is the program's arithmetic on an independently accepted quantity, an approved rule and
        # published unit prices, all of which were reviewed already; the approver signs it off directly.
        # A draft reviewed under the former two-step flow keeps its reviewer out of the approval as well.
        reviewer=actions('settlement',draft.pk).filter(action='reviewed').last() if head=='reviewed' else None
        if head not in ('calculated','reviewed') or actor.pk in (owner,quantity_event.actor_id) or (reviewer and actor.pk==reviewer.actor_id):raise ValidationError('审批人需独立于填报人及工程量审核人')
        if extra_event and actor.pk==extra_event.actor_id:raise ValidationError('审批人需独立于协议外补充额外审核人')
        quantity_actor=fresh_actor(quantity_event.actor)
        if not quantity_actor or not quantity_actor.has_perm('core.review_work_quantity'):raise ValidationError('前置审核身份已失效')
    elif action=='returned':
        if head not in ('calculated','reviewed') or actor.pk==owner:raise ValidationError('独立复核人只能退回未批准结算')
    elif action=='withdrawn':
        if head!='calculated' or actor.pk!=owner:raise ValidationError('填报人仅可在结算复核前撤回')
    else:raise ValidationError('结算状态操作无效')
    event=append(actor,'settlement',draft,action,reason,{'snapshot_sha256':snapshot_hash,'total':draft.snapshot['total'],'simulated_business':draft.snapshot['simulated_business']},idempotency_key,expected_state=head)
    if action=='approved' and draft.work_order.supersedes_id:
        previous=SettlementDraft.objects.filter(work_order=draft.work_order.supersedes).order_by('-revision').first()
        if previous and state('settlement',previous.pk)=='approved':append(actor,'settlement',previous,'superseded','已批准更正工单结算：'+reason,{'replacement_settlement_id':str(draft.pk),'original_snapshot_sha256':previous.snapshot['snapshot_sha256']},expected_state='approved')
    return event

def authorized_drafts(actor):
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm('core.view_business_settlement'):return SettlementDraft.objects.none()
    from backend.workbench import document_access
    if document_access.enabled():
        from backend.workbench.document_business import allowed_contracts
        return SettlementDraft.objects.filter(snapshot__schema=SETTLEMENT_SCHEMA,work_order__agreement__in=allowed_contracts(actor)).select_related('work_order__agreement__supplier_contract__supplier','rule')
    source_ids=SourceGrant.objects.filter(user=actor,revoked_at__isnull=True).values('occurrence_id')
    return SettlementDraft.objects.filter(snapshot__schema=SETTLEMENT_SCHEMA,work_order__agreement__supplier_contract__supplier__in=scoped_suppliers(actor),work_order__agreement__primary_evidence__occurrence_id__in=source_ids).select_related('work_order__agreement__supplier_contract__supplier','rule')

def ledger_summary(actor):
    rows=[];suppliers={};categories={};total=Decimal(0)
    for draft in authorized_drafts(actor).order_by('-created_at'):
        if state('settlement',draft.pk)!='approved':continue
        validate_settlement(draft);chain_head('settlement',draft.pk)
        if draft.snapshot['simulated_business']:continue
        supplier=draft.work_order.agreement.supplier_contract.supplier
        amount=Decimal(draft.snapshot['total']);total+=amount;suppliers[supplier.name]=suppliers.get(supplier.name,Decimal(0))+amount
        for category,value in draft.snapshot['category_totals'].items():categories[category]=categories.get(category,Decimal(0))+Decimal(value)
        rows.append(draft)
    return {'rows':rows,'total':format(total,'.2f'),'suppliers':{k:format(v,'.2f') for k,v in suppliers.items()},'categories':{k:format(v,'.2f') for k,v in categories.items()}}

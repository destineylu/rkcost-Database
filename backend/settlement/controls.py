"""Explicit version windows and measurement partition controls on original facts."""
import uuid
from datetime import date
from decimal import Decimal
from django.db import transaction
from django.core.exceptions import ValidationError
from backend.core.models import FrameworkControlProposal as Proposal, FrameworkControlDecision as Decision, ContractVersion, Evidence, WorkOrder, SourceGrant, PricePublication
from backend.core.validation import canonical_digest
from backend.pricing.contract_release import actor_for,text,check_contract,audit
from . import services as formal

def head(proposal):return Decision.objects.filter(proposal=proposal).order_by('-created_at','-id').first()

def intact(proposal):
    if proposal.snapshot_sha256!=canonical_digest(proposal.payload):raise ValidationError('框架控制材料指纹不符')
    latest=head(proposal)
    if not latest or latest.action!='confirmed' or latest.proposal_sha256!=proposal.snapshot_sha256:raise ValidationError('框架控制尚未独立确认或已撤销')
    permission='core.confirm_framework_terms' if proposal.kind=='version_window' else 'core.review_work_quantity'
    actor_for(latest.actor,permission)
    if latest.actor_id==proposal.creator_id:raise ValidationError('框架控制确认不独立')
    return latest

def valid_window(actor,old,observed,publication_id=None):
    if not observed:return False
    if isinstance(observed,str):observed=date.fromisoformat(observed)
    latest=ContractVersion.objects.filter(cluster=old.cluster).order_by('-version').first()
    for proposal in Proposal.objects.filter(kind='version_window',payload__old_contract_id=str(old.pk),contract=latest):
        try:
            decision=intact(proposal);p=proposal.payload
            if not p.get('publication_ids'):continue
            if publication_id is not None and str(publication_id) not in p['publication_ids']:continue
            if not date.fromisoformat(p['date_from'])<=observed<=date.fromisoformat(p['date_to']):continue
            if p['old_contract_sha256']!=canonical_digest(old.snapshot) or p['current_contract_sha256']!=canonical_digest(latest.snapshot):continue
            if formal.agreement_status(latest)!='active' or latest.authority_state!='confirmed' or not latest.applicability_confirmed:continue
            for person in (actor,proposal.creator,decision.actor):
                formal.require_access(person,old);formal.require_access(person,latest)
                formal.explicit_proof(person,latest,p['evidence_id'])
            return True
        except ValidationError:continue
    return False

@transaction.atomic
def propose_window(actor,current,*,old_contract_id,date_from,date_to,evidence_id,scope,reason,publication_ids=None):
    actor=actor_for(actor,'core.confirm_framework_terms');formal._lock_contract(current);check_contract(actor,current)
    old=ContractVersion.objects.get(pk=old_contract_id);formal.require_access(actor,old)
    if old.cluster_id!=current.cluster_id or old.version>=current.version or old.authority_state!='confirmed':raise ValidationError('只能声明同一协议中已确认的较旧版本')
    start=date.fromisoformat(date_from);end=date.fromisoformat(date_to)
    if start>end or not old.validity_from<=start<=end<=old.validity_to:raise ValidationError('适用窗口须处于旧协议有效日期内')
    proof=formal.explicit_proof(actor,current,evidence_id)
    ids=sorted({str(uuid.UUID(str(x))) for x in (publication_ids or [])})
    if not 1<=len(ids)<=500:raise ValidationError('请明确选择1至500条旧版本已批准发布单价，不把范围说明自动扩大为全部旧价')
    publications=list(PricePublication.objects.filter(pk__in=ids,price__line__contract=old))
    if len(publications)!=len(ids):raise ValidationError('指定发布单价不属于该旧版本')
    for pub in publications:
        if pub.approved_scope.get('framework_settlement') is not True:raise ValidationError('指定旧价未批准结算用途')
        formal.explicit_proof(actor,old,pub.price.primary_evidence_id)
    for item in Proposal.objects.filter(kind='version_window',contract=current,payload__old_contract_id=str(old.pk)):
        decision=head(item)
        if decision and decision.action=='confirmed' and date.fromisoformat(item.payload['date_from'])<=end and date.fromisoformat(item.payload['date_to'])>=start:raise ValidationError('已有重叠适用窗口，请先撤销旧声明')
    p={'schema':'RONGKE-VERSION-WINDOW-v1','old_contract_id':str(old.pk),'old_contract_sha256':canonical_digest(old.snapshot),
        'current_contract_sha256':canonical_digest(current.snapshot),'date_from':date_from,'date_to':date_to,
        'evidence_id':str(proof.pk),'scope':text(scope,'补充协议及工程范围限制',8),'reason':text(reason,'版本适用依据',8),
        'publication_ids':ids,
        'mode':'EXPLICIT_OLD_VERSION_WORK_ORDER_ONLY','simulation_only':bool(current.snapshot.get('simulation_only'))}
    proposal=Proposal.objects.create(contract=current,creator=actor,kind='version_window',payload=p,snapshot_sha256=canonical_digest(p))
    audit(actor,'framework.version_window_proposed',proposal,{'sha256':proposal.snapshot_sha256});return proposal

@transaction.atomic
def propose_allocation(actor,contract,*,evidence_id,parts,scope,reason):
    actor=actor_for(actor,'core.submit_work_order');formal._lock_contract(contract);check_contract(actor,contract)
    proof=formal.explicit_proof(actor,contract,evidence_id);fields=proof.raw_observation.get('fields',{})
    if proof.extraction_method not in ('native_work_quantity_upload','site_measurement_attestation'):raise ValidationError('分摊总量须来自现场计量原件，不能分摊协议单价基数')
    total=Decimal(str(fields.get('quantity','NaN')))
    if not total.is_finite() or total<=0 or not isinstance(parts,list) or not 2<=len(parts)<=100:raise ValidationError('明确分配2至100份正工程量')
    clean=[]
    for part in parts:
        value=Decimal(str(part['quantity']))
        if not value.is_finite() or value<=0:raise ValidationError('每份工程量须正数')
        clean.append({'label':text(part['label'],'对应工单/计量段',1,100),'quantity':format(value,'f')})
    if len({x['label'] for x in clean})!=len(clean) or sum(Decimal(x['quantity']) for x in clean)!=total:raise ValidationError('分配标签不能重复，所有明确分量之和必须精确等于原件总量')
    for work in WorkOrder.objects.filter(agreement__cluster=contract.cluster,source_snapshot__schema=formal.WORK_SCHEMA):
        if WorkOrder.objects.filter(supersedes=work).exists() or formal.state('work_order',work.pk) in ('returned','withdrawn'):continue
        if str(proof.pk) in {r['measurement_evidence_id'] for r in work.source_snapshot['lines']}:raise ValidationError('总量已被有效工单使用，不能再分配')
    for previous in Proposal.objects.filter(kind='measurement_allocation',payload__parent_evidence_id=str(proof.pk)):
        decision=head(previous)
        if decision and decision.action=='confirmed':raise ValidationError('该总量已有有效分配，不能重复创建')
    p={'schema':'RONGKE-MEASUREMENT-ALLOCATION-v1','parent_evidence_id':str(proof.pk),'parent_fields_sha256':canonical_digest(fields),
        'total':format(total,'f'),'unit':fields['unit'],'parts':clean,'scope':text(scope,'明确计量分配规则',8),'reason':text(reason,'分配依据',8),
        'contract_sha256':canonical_digest(contract.snapshot),'simulation_only':bool(contract.snapshot.get('simulation_only'))}
    proposal=Proposal.objects.create(contract=contract,creator=actor,kind='measurement_allocation',payload=p,snapshot_sha256=canonical_digest(p))
    audit(actor,'framework.measurement_allocation_proposed',proposal,{'sha256':proposal.snapshot_sha256});return proposal

@transaction.atomic
def decide(actor,proposal,*,action,reason,token):
    permission='core.confirm_framework_terms' if proposal.kind=='version_window' else 'core.review_work_quantity'
    actor=actor_for(actor,permission);formal._lock_contract(proposal.contract);formal.require_access(actor,proposal.contract)
    if proposal.creator_id==actor.pk:raise ValidationError('必须由另一名授权人员独立确认')
    token=uuid.UUID(str(token))
    prior=Decision.objects.filter(idempotency_key=token).first()
    if prior:
        if (prior.proposal_id,prior.actor_id,prior.action,prior.reason)!=(proposal.pk,actor.pk,action,reason):raise ValidationError('操作标识冲突')
        return prior
    if canonical_digest(proposal.payload)!=proposal.snapshot_sha256 or action not in ('confirmed','returned','revoked'):raise ValidationError('材料或操作无效')
    previous=head(proposal)
    if action=='revoked' and (not previous or previous.action!='confirmed'):raise ValidationError('只能撤销当前确认')
    if previous and previous.action=='confirmed' and action!='revoked':raise ValidationError('已确认声明不得覆盖，请先撤销并重提')
    proof_id=proposal.payload.get('evidence_id') or proposal.payload['parent_evidence_id']
    proof=formal.explicit_proof(actor,proposal.contract,proof_id)
    if proposal.kind=='version_window' and action=='confirmed':
        check_contract(actor,proposal.contract,review=False)
        old=ContractVersion.objects.get(pk=proposal.payload['old_contract_id']);formal.require_access(actor,old)
        if canonical_digest(old.snapshot)!=proposal.payload['old_contract_sha256']:raise ValidationError('旧版合同依据已变化')
        for other in Proposal.objects.filter(kind='version_window',contract=proposal.contract,payload__old_contract_id=str(old.pk)).exclude(pk=proposal.pk):
            decision=head(other)
            if decision and decision.action=='confirmed' and other.payload['date_from']<=proposal.payload['date_to'] and other.payload['date_to']>=proposal.payload['date_from']:raise ValidationError('另一个有效版本窗口已经覆盖本日期，禁止重叠确认')
    if proposal.kind=='measurement_allocation':
        p=proposal.payload;fields=proof.raw_observation.get('fields',{})
        if action=='confirmed':
            for other in Proposal.objects.filter(kind='measurement_allocation',payload__parent_evidence_id=p['parent_evidence_id']).exclude(pk=proposal.pk):
                decision=head(other)
                if decision and decision.action=='confirmed':raise ValidationError('同一原件总量已有另一有效分配，禁止重复确认')
        if canonical_digest(fields)!=p['parent_fields_sha256'] or sum(Decimal(x['quantity']) for x in p['parts'])!=Decimal(p['total']):raise ValidationError('分配总量或依据已变化')
        for work in WorkOrder.objects.filter(agreement__cluster=proposal.contract.cluster,source_snapshot__schema=formal.WORK_SCHEMA):
            if WorkOrder.objects.filter(supersedes=work).exists() or formal.state('work_order',work.pk) in ('returned','withdrawn'):continue
            ids={r['measurement_evidence_id'] for r in work.source_snapshot['lines']}
            children=Evidence.objects.filter(raw_observation__allocation_id=str(proposal.pk)).values_list('pk',flat=True)
            if action=='revoked' and ids & {str(x) for x in children}:raise ValidationError('分量已有有效工单引用，先按原工单撤回/更正规则处理，不直接撤销依据')
            if action=='confirmed' and str(proof.pk) in ids:raise ValidationError('原总量已被有效工单采用，不能确认分配')
        if action=='confirmed':
            for index,part in enumerate(p['parts'],1):
                Evidence.objects.get_or_create(occurrence=proof.occurrence,key=f'allocation:{proposal.pk}:{index}',extraction_version=p['schema'],defaults={
                    'locator':proof.locator,'locator_raw':proof.locator_raw,'extraction_method':'controlled_measurement_allocation',
                    'raw_observation':{'extraction_state':'parsed','fields':{'quantity':part['quantity'],'unit':p['unit'],'name':part['label']},
                        'allocation_id':str(proposal.pk),'part':index,'parent_evidence_id':str(proof.pk),'proposal_sha256':proposal.snapshot_sha256}})
    result=Decision.objects.create(proposal=proposal,actor=actor,action=action,reason=text(reason,'独立确认依据',8),proposal_sha256=proposal.snapshot_sha256,idempotency_key=token)
    audit(actor,'framework.control.'+action,proposal,{'decision_id':str(result.pk),'sha256':proposal.snapshot_sha256});return result

def check_allocation(proof):
    data=proof.raw_observation
    if proof.extraction_method=='controlled_measurement_allocation':
        proposal=Proposal.objects.get(pk=data['allocation_id']);decision=intact(proposal);p=proposal.payload
        parent=Evidence.objects.get(pk=p['parent_evidence_id'])
        for person in (proposal.creator,decision.actor):
            if not SourceGrant.objects.filter(user=person,user__is_active=True,occurrence=parent.occurrence,can_review=True,revoked_at__isnull=True).exists():raise ValidationError('工程量分配确认人员的原件审核授权已失效')
        if parent.occurrence_id!=proof.occurrence_id or canonical_digest(parent.raw_observation['fields'])!=p['parent_fields_sha256'] or data['proposal_sha256']!=proposal.snapshot_sha256:raise ValidationError('分量与总量原件不符')
        part=p['parts'][data['part']-1]
        if data['fields']!={'quantity':part['quantity'],'unit':p['unit'],'name':part['label']}:raise ValidationError('分量记录损坏')
    else:
        for proposal in Proposal.objects.filter(kind='measurement_allocation',payload__parent_evidence_id=str(proof.pk)):
            decision=head(proposal)
            if decision and decision.action=='confirmed':raise ValidationError('该原件总量已经受控分配，只能引用指定分量，禁止再结算总量')

@transaction.atomic
def register_site(actor,contract,*,path,sha256,locator,quantity,unit,name,reason,grant_user_ids):
    from backend.pricing.contract_release import verified_source,confirm_links
    from backend.core.validation import locator_contract
    actor=actor_for(actor,'core.submit_work_order');formal._lock_contract(contract);check_contract(actor,contract)
    if path.suffix.lower() not in ('.pdf','.docx'):raise ValidationError('现场转录依据仅接受原始PDF或Word签证/计量附件')
    value=Decimal(str(quantity));locator_contract(locator)
    if not value.is_finite() or not 0<value<Decimal('1e15') or locator.get('kind')=='file':raise ValidationError('需要正工程量与具体页码/段落定位')
    occurrence=verified_source(path,sha256,actor,grant_user_ids=set(grant_user_ids)|{actor.pk})
    if path.suffix.lower()=='.pdf' and locator.get('kind')!='pdf':raise ValidationError('PDF计量附件必须明确页码')
    if path.suffix.lower()=='.docx' and locator.get('kind')!='body':raise ValidationError('Word计量附件必须明确段落/签证位置')
    if path.suffix.lower()=='.docx':
        import re
        from backend.ingestion.parsers.package import Package
        from backend.ingestion.parsers.docx import W
        block=re.fullmatch(r'p:([1-9]\d*)',str(locator.get('block','')))
        if not block:raise ValidationError('Word计量附件请使用明确段落p:1、p:2等定位')
        with path.open('rb') as stream:
            package=Package(stream)
            try:count=len(list(package.xml('word/document.xml').iter(W+'p')))
            finally:package.close()
        if int(block[1])>count:raise ValidationError('计量段落超出原Word附件范围')
    if path.suffix.lower()=='.pdf':
        from pathlib import Path
        import pypdfium2
        with pypdfium2.PdfDocument(str(path)) as document:
            if locator['page']>len(document):raise ValidationError('计量页码超出原PDF范围')
    fields={'name':text(name,'计量项目',1,200),'unit':text(unit,'原单位',1,30),'quantity':format(value,'f')}
    observation={'extraction_state':'parsed','fields':fields,'declared_by':actor.pk,'reason':text(reason,'现场计量记录依据',8),
        'approval_state':'USER_TRANSCRIBED_NOT_QUANTITY_APPROVED','source_sha256':sha256}
    existing=list(Evidence.objects.filter(occurrence=occurrence,locator=locator,extraction_method='site_measurement_attestation'))
    if len(existing)>1:raise ValidationError('同一原件位置存在多份计量转录，先核查来源，不再新增')
    if existing:
        proof=existing[0]
        if proof.raw_observation.get('fields')!=fields:raise ValidationError('同一原件位置已转录不同工程量；须附正式更正原件，不能生成另一计量行重复结算')
    else:
        key='site-measurement:'+canonical_digest(locator)
        proof=Evidence.objects.create(occurrence=occurrence,key=key,extraction_version='RONGKE-SITE-MEASUREMENT-v1',
            locator=locator,locator_raw=str(locator),extraction_method='site_measurement_attestation',raw_observation=observation)
    confirm_links(actor,contract,[proof],reason)
    audit(actor,'framework.site_measurement_registered',proof,{'sha256':sha256,'quantity_approved':False})
    return proof

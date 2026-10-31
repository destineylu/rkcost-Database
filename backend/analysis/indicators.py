"""Approved settlement -> immutable candidate -> independent scope decision."""
import uuid
from decimal import Decimal, localcontext, ROUND_HALF_UP
from django.conf import settings
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from backend.core.models import SettlementIndicatorCandidate, IndicatorApplicabilityDecision, SettlementDraft, Evidence
from backend.core.validation import canonical_digest
from backend.pricing.contract_release import actor_for, text, audit
from backend.settlement import services as settlement

def validate_source(actor,draft):
    settlement.require_access(actor,draft.work_order.agreement)
    if settlement.state('settlement',draft.pk)!='approved':raise ValidationError('只有当前已批准结算可以生成指标候选')
    settlement.chain_head('settlement',draft.pk)
    settlement.validate_current(actor,draft)
    event=settlement.actions('settlement',draft.pk).filter(action='approved').last()
    actor_for(event.actor,'core.approve_settlement')
    return draft

@transaction.atomic
def prepare(actor,draft_id,*,denominator,unit,denominator_evidence_id,scope,category,building,project_type,reason):
    actor=actor_for(actor,'core.prepare_cost_indicator')
    draft=SettlementDraft.objects.select_for_update().get(pk=draft_id);settlement._lock_contract(draft.work_order.agreement)
    validate_source(actor,draft)
    try:value=Decimal(denominator)
    except Exception as exc:raise ValidationError('分母必须为明确的正数') from exc
    if not value.is_finite() or not 0<value<Decimal('1e15') or len(str(denominator))>100:raise ValidationError('分母超出范围')
    proof=settlement.explicit_proof(actor,draft.work_order.agreement,denominator_evidence_id)
    fields=proof.raw_observation.get('fields',{})
    # Do not accept an arbitrary contract attachment as proof of floor area.
    if proof.extraction_method not in ('native_work_quantity_upload','site_measurement_attestation') or str(fields.get('unit'))!=unit or Decimal(str(fields.get('quantity','NaN')))!=value:
        raise ValidationError('分母必须与明确计量依据中的数值、原单位一致，不能猜测建筑面积')
    simulated=bool(draft.snapshot.get('simulated_business'))
    if simulated and not getattr(settings,'BUSINESS_SIMULATION_ONLY',False):raise ValidationError('模拟结算只能在隔离验收环境生成模拟指标')
    with localcontext() as ctx:
        ctx.prec=70;indicator=(Decimal(draft.snapshot['total'])/value).quantize(Decimal('.0001'),rounding=ROUND_HALF_UP)
    payload={'schema':'RONGKE-SETTLEMENT-INDICATOR-v1','settlement_sha256':draft.snapshot['snapshot_sha256'],
        'numerator':draft.snapshot['total'],'numerator_basis':'本结算全部已批准清单+明确固定调整+本结算税费；不是整个项目总造价',
        'denominator':format(value,'f'),'denominator_unit':text(unit,'分母原单位',1,30),'denominator_evidence_id':str(proof.pk),
        'value':format(indicator,'f'),'unit':'元/'+unit,'formula':'本结算批准总额/明确计量分母，保留4位小数ROUND_HALF_UP',
        'scope':text(scope,'指标工程范围',8),'category':text(category,'类别',1,80),'building':text(building,'楼栋',1,80),
        'project_type':text(project_type,'项目类型',1,80),'reason':text(reason,'候选依据',8),
        'tax_mode':draft.snapshot['tax_mode'],'tax_rate':draft.snapshot['tax_rate'],
        'year':draft.work_order.work_date.year,'data_type':'实际结算造价指标候选','simulated_business':simulated,
        'source_price_revision_ids':[r['price_revision_id'] for r in draft.snapshot['rows'] if r.get('price_revision_id')]}
    candidate=SettlementIndicatorCandidate.objects.create(settlement=draft,creator=actor,payload=payload,snapshot_sha256=canonical_digest(payload))
    audit(actor,'indicator.prepared',candidate,{'sha256':candidate.snapshot_sha256,'simulated_business':simulated});return candidate

def validate_candidate(actor,candidate):
    validate_source(actor,candidate.settlement)
    if candidate.snapshot_sha256!=canonical_digest(candidate.payload) or candidate.payload['settlement_sha256']!=candidate.settlement.snapshot['snapshot_sha256']:
        raise ValidationError('候选与原批准结算指纹不一致')
    proof=settlement.explicit_proof(actor,candidate.settlement.work_order.agreement,candidate.payload['denominator_evidence_id'])
    fields=proof.raw_observation.get('fields',{})
    if fields.get('unit')!=candidate.payload['denominator_unit'] or Decimal(str(fields.get('quantity','NaN')))!=Decimal(candidate.payload['denominator']):raise ValidationError('分母依据变化')
    return candidate

@transaction.atomic
def decide(actor,candidate_id,*,action,scope,reason,token):
    actor=actor_for(actor,'core.confirm_cost_indicator')
    candidate=SettlementIndicatorCandidate.objects.select_for_update().get(pk=candidate_id)
    settlement._lock_contract(candidate.settlement.work_order.agreement);validate_candidate(actor,candidate)
    if actor.pk==candidate.creator_id:raise ValidationError('指标适用范围须另一名授权人员独立确认')
    if action not in ('confirmed','returned','revoked'):raise ValidationError('指标操作无效')
    scope=text(scope,'适用与排除范围',8);reason=text(reason,'确认依据',8)
    previous=IndicatorApplicabilityDecision.objects.filter(candidate=candidate).order_by('-created_at').first()
    token=uuid.UUID(str(token));prior=IndicatorApplicabilityDecision.objects.filter(idempotency_key=token).first()
    if prior:
        if (prior.actor_id,prior.candidate_id,prior.action,prior.scope,prior.reason)!=(actor.pk,candidate.pk,action,scope,reason):raise ValidationError('操作标识冲突')
        return prior
    if action=='revoked' and (not previous or previous.action!='confirmed'):raise ValidationError('只有已确认指标可以撤销')
    if previous and previous.action=='confirmed' and action!='revoked':raise ValidationError('已确认范围不能覆盖修改，请先撤销并创建新候选')
    decision=IndicatorApplicabilityDecision.objects.create(candidate=candidate,actor=actor,action=action,scope=scope,reason=reason,candidate_sha256=candidate.snapshot_sha256,idempotency_key=token)
    audit(actor,'indicator.'+action,candidate,{'decision_id':str(decision.pk),'candidate_sha256':candidate.snapshot_sha256});return decision

def accessible(actor,*,confirmed_only=False):
    allowed=settlement.authorized_drafts(actor)
    results=[]
    for candidate in SettlementIndicatorCandidate.objects.filter(settlement__in=allowed).select_related('settlement__work_order__agreement','creator').order_by('-created_at'):
        try:validate_candidate(actor,candidate)
        except (ValidationError,PermissionDenied):continue
        decision=IndicatorApplicabilityDecision.objects.filter(candidate=candidate).select_related('actor').order_by('-created_at').first()
        state=decision.action if decision else 'pending'
        if decision and (not decision.actor.is_active or not decision.actor.has_perm('core.confirm_cost_indicator') or decision.candidate_sha256!=candidate.snapshot_sha256):state='invalid'
        if confirmed_only and (state!='confirmed' or candidate.payload['simulated_business']):continue
        results.append({'candidate':candidate,'decision':decision,'state':state})
    return results

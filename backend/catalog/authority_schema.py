"""Strict authority observations; unknown values never become applicable facts."""
import copy
import re
import uuid
from datetime import date

from django.core.exceptions import ValidationError
from backend.core.validation import canonical_digest

SCHEMA = 'T10-B3.2-authority-v1'
FIELDS = ('identity','business_number','execution_basis','scope','pricing_mode',
          'validity_from','validity_to','tax_basis','supply_mode')
IDENTITY_FIELDS = ('identity','execution_basis')
APPLICABILITY_FIELDS = tuple(f for f in FIELDS if f != 'business_number')
CONFIRMED_OPTIONS = {'pricing_mode':{'unit_rate','lump_sum','framework_unit_rate'},
    'tax_basis':{'included','excluded'},'supply_mode':{'contractor_supplied','owner_supplied','mixed'}}


def identifier(value, nullable=False):
    if value is None and nullable:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError('authority_invalid_identifier') from None


def text(value, nullable=False):
    if nullable and value is None:
        return
    if not isinstance(value,str) or not value.strip() or len(value)>5000 or '\x00' in value:
        raise ValidationError('authority_invalid_text')


def proof_set(source):
    return set(source['evidence_ids'])


def normalize_request(payload):
    if not isinstance(payload,dict) or set(payload) != {
        'expected_version_id','operation','primary_evidence_id','observations',
        'sources','unresolved','resolutions','reason','idempotency_key'}:
        raise ValidationError('authority_invalid_request')
    value=copy.deepcopy(payload)
    value['expected_version_id']=identifier(value['expected_version_id'])
    value['primary_evidence_id']=identifier(value['primary_evidence_id'])
    key=identifier(value.pop('idempotency_key'))
    if value['operation'] not in ['candidate','identity','applicability']:
        raise ValidationError('authority_invalid_operation')
    text(value['reason'])
    if not isinstance(value['observations'],dict) or set(value['observations']) != set(FIELDS):
        raise ValidationError('authority_invalid_observations')
    sources=value['sources']
    if not isinstance(sources,list) or not 0<len(sources)<=20:
        raise ValidationError('authority_invalid_sources')
    occurrence_ids=set();proof_ids=set()
    for source in sources:
        if not isinstance(source,dict) or set(source) != {
            'occurrence_id','expected_revision_id','evidence_ids','evidence_sha256','relation_kind','resolutions'}:
            raise ValidationError('authority_invalid_source')
        source['occurrence_id']=identifier(source['occurrence_id'])
        source['expected_revision_id']=identifier(source['expected_revision_id'],True)
        if source['occurrence_id'] in occurrence_ids:
            raise ValidationError('authority_duplicate_source')
        occurrence_ids.add(source['occurrence_id'])
        if not isinstance(source['evidence_ids'],list) or not 0<len(source['evidence_ids'])<=20:
            raise ValidationError('authority_invalid_proofs')
        source['evidence_ids']=[identifier(v) for v in source['evidence_ids']]
        if len(proof_set(source)) != len(source['evidence_ids']) or proof_ids & proof_set(source):
            raise ValidationError('authority_duplicate_proof')
        proof_ids |= proof_set(source)
        if source['relation_kind'] not in ['contract_text','quote_attachment','pricing_explanation',
            'technical_requirement','boq_detail','summary_attachment']:
            raise ValidationError('authority_invalid_relation')
        if not isinstance(source['evidence_sha256'],dict) or set(source['evidence_sha256']) != proof_set(source):
            raise ValidationError('authority_proof_fingerprint_required')
        if any(not isinstance(v,str) or not re.fullmatch('[0-9a-f]{64}',v) for v in source['evidence_sha256'].values()):
            raise ValidationError('authority_invalid_fingerprint')
        source['evidence_ids'].sort()
        resolutions_contract(source['resolutions'],proof_set(source))
    if len(proof_ids)>100 or value['primary_evidence_id'] not in proof_ids:
        raise ValidationError('authority_primary_proof_required')
    for field,observation in value['observations'].items():
        if not isinstance(observation,dict) or set(observation) != {'value','evidence_id','reason'}:
            raise ValidationError('authority_invalid_observation:'+field)
        text(observation['value'],True)
        if observation['value'] is None:
            if observation['evidence_id'] is not None or observation['reason'] is not None:
                raise ValidationError('authority_unknown_has_no_assertion:'+field)
        else:
            observation['evidence_id']=identifier(observation['evidence_id'])
            if observation['evidence_id'] not in proof_ids:
                raise ValidationError('authority_observation_proof_required:'+field)
            text(observation['reason'])
    unresolved=value['unresolved']
    if not isinstance(unresolved,list) or len(unresolved)>100 or any(not isinstance(v,str) or not re.fullmatch('[A-Za-z0-9_.:-]{1,120}',v) for v in unresolved) or len(set(unresolved))!=len(unresolved):
        raise ValidationError('authority_invalid_issues')
    unresolved.sort()
    resolutions_contract(value['resolutions'],proof_ids)
    sources.sort(key=lambda source:source['occurrence_id'])
    value['schema']=SCHEMA
    return value,key


def resolutions_contract(value,proof_ids):
    if not isinstance(value,dict) or len(value)>100:
        raise ValidationError('authority_invalid_resolutions')
    for issue,resolution in value.items():
        if not isinstance(issue,str) or not re.fullmatch('[A-Za-z0-9_.:-]{1,120}',issue):
            raise ValidationError('authority_invalid_issue')
        if not isinstance(resolution,dict) or set(resolution) != {'reason','evidence_id'}:
            raise ValidationError('authority_invalid_resolution')
        text(resolution['reason'])
        resolution['evidence_id']=identifier(resolution['evidence_id'])
        if resolution['evidence_id'] not in proof_ids:
            raise ValidationError('authority_resolution_proof_required')


def confirmation_blockers(request,previous_issues=()):
    if request['operation']=='candidate':
        return []
    missing=[]
    for issue in sorted(set(request['unresolved']) | set(previous_issues)):
        if issue not in request['resolutions']:
            missing.append('authority_unresolved:'+issue)
    required=APPLICABILITY_FIELDS if request['operation']=='applicability' else IDENTITY_FIELDS
    for field in required:
        if request['observations'][field]['value'] is None:
            missing.append('authority_observation_required:'+field)
    if request['operation']=='applicability':
        observations=request['observations']
        for field,options in CONFIRMED_OPTIONS.items():
            value=observations[field]['value']
            if value is not None and value not in options:
                missing.append('authority_unsupported_basis:'+field)
        try:
            raw_dates=[observations[f]['value'] for f in ['validity_from','validity_to']]
            if any(not isinstance(v,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',v) for v in raw_dates):
                raise ValueError
            dates=[date.fromisoformat(v) for v in raw_dates]
            if dates[1]<dates[0]:raise ValueError
        except (TypeError,ValueError):missing.append('authority_validity_pair_required')
    return missing


def snapshot_contract(contract):
    """Validate B3.2 snapshots without changing legacy candidate snapshots."""
    snapshot=contract.snapshot
    if not isinstance(snapshot,dict) or snapshot.get('schema') != SCHEMA:
        raise ValidationError('authority_snapshot_schema_required')
    if set(snapshot) != {'schema','content','sha256'} or not isinstance(snapshot['content'],dict):
        raise ValidationError('authority_snapshot_invalid')
    content=snapshot['content']
    if canonical_digest(content) != snapshot['sha256'] or set(content) != {
        'contract_id','cluster_id','version','supersedes_id','actor_id','request',
        'request_sha256','sources','remaining_issues','price_approved'}:
        raise ValidationError('authority_snapshot_corrupt')
    request=content['request']
    normalized,_=normalize_request({
        **{k:v for k,v in request.items() if k!='schema'},'idempotency_key':str(uuid.UUID(int=0))})
    if normalized != request or canonical_digest(request)!=content['request_sha256']:
        raise ValidationError('authority_request_corrupt')
    if content['price_approved'] is not False or (content['contract_id'],content['cluster_id'],content['version'],content['supersedes_id']) != (
        str(contract.id),str(contract.cluster_id),contract.version,str(contract.supersedes_id)):
        raise ValidationError('authority_snapshot_context_mismatch')
    operation=request['operation']
    if contract.authority_state != ('candidate' if operation=='candidate' else 'confirmed') or contract.applicability_confirmed != (operation=='applicability'):
        raise ValidationError('authority_state_mismatch')
    if not isinstance(content['remaining_issues'],list) or not isinstance(content['sources'],list):
        raise ValidationError('authority_issues_invalid')
    if len(content['sources']) != len(request['sources']):
        raise ValidationError('authority_sources_mismatch')
    for source,context in zip(request['sources'],content['sources']):
        if context.get('occurrence_id')!=source['occurrence_id'] or not isinstance(context.get('proofs'),list):
            raise ValidationError('authority_sources_mismatch')
        manifests={p['evidence_id']:p for p in context['proofs']}
        if set(manifests)!=proof_set(source) or any(canonical_digest(manifests[p])!=source['evidence_sha256'][p] for p in manifests):
            raise ValidationError('authority_proof_snapshot_mismatch')
    if operation!='candidate' and (content['remaining_issues'] or confirmation_blockers(request)):
        raise ValidationError('authority_confirmation_incomplete')
    if contract.primary_evidence_id is None or str(contract.primary_evidence_id)!=request['primary_evidence_id']:
        raise ValidationError('authority_primary_mismatch')
    expected_name=request['observations']['identity']['value']
    if expected_name is not None and contract.name != expected_name:
        raise ValidationError('authority_identity_mismatch')
    if contract.business_number != request['observations']['business_number']['value']:
        raise ValidationError('authority_number_mismatch')
    if operation=='applicability':
        if (str(contract.validity_from),str(contract.validity_to),contract.pricing_mode) != (
            request['observations']['validity_from']['value'],request['observations']['validity_to']['value'],request['observations']['pricing_mode']['value']):
            raise ValidationError('authority_applicability_mismatch')
    elif contract.validity_from is not None or contract.validity_to is not None or contract.pricing_mode!='not_confirmed':
        raise ValidationError('authority_pending_not_applicable')

"""Transactional raw candidate edits, fresh grants and immutable history."""
import copy
import uuid
import re
from django.db import transaction,IntegrityError,OperationalError
from django.db.models import F
from django.core.exceptions import ValidationError
from backend.core.models import PriceDraftRevision,SourceOccurrence,Evidence,AuditEvent
from backend.core.validation import canonical_digest
from backend.catalog.policy import fresh_actor,required_occurrences,has_review_grants
from backend.workbench.services import authorized_revision
from backend.ingestion.storage import LocalStorage,IngestionError
from backend.ingestion.access import open_evidence
from backend.ingestion.parsers import REJECTED_VERSIONS
from django.conf import settings
from .access import authorized_candidate
from .mapping import NUMERIC,decimal_capacity
from .draft_validation import EDIT_FIELDS,raw_value,snapshot_contract

REQUEST_KEYS={'base_sha256','expected_revision_id','idempotency_key','operation','field','value','reason','evidence_id','locator'}

def identity(value,nullable=False):
    if nullable and value is None:return None
    try:return str(uuid.UUID(str(value)))
    except (ValueError,TypeError,AttributeError):raise IngestionError('draft_invalid_request') from None

def initial_snapshot(packet):
    fields={f['key']:{'value':f['candidate_text'],'state':'unknown' if f['candidate_text'] is None else 'pending',
        'evidence_id':f['evidence_id'],'locator':copy.deepcopy(f['locator']),'reason':None} for f in packet['fields']}
    for key in set(EDIT_FIELDS)-set(fields):
        value=packet.get(key) if key in ['zone_candidate','stage'] else None
        fields[key]={'value':value,'state':'unknown' if value is None else 'pending','evidence_id':None,'locator':{},'reason':None}
    return {'schema':'T10-B2-draft-v1','origin':copy.deepcopy(packet),'fields':fields,'notes':[],'business_approved':False,'publishable':False}

def current_draft(packet):
    return PriceDraftRevision.objects.filter(occurrence_id=packet['occurrence_id'],candidate_key=packet['id']).order_by('-revision').first()

def can_edit(actor,entry):
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm('core.add_pricedraftrevision'):return False
    try:link=authorized_revision(actor,entry['packet']['association']['revision_id'])
    except IngestionError:return False
    return has_review_grants(actor,required_occurrences(link.occurrence,link.contract,link.cluster,link.evidence_ids))

def checked_snapshot(draft):
    if canonical_digest(draft.snapshot)!=draft.snapshot_sha256:raise IngestionError('draft_corrupt')
    try:snapshot_contract(draft.snapshot)
    except ValidationError:raise IngestionError('draft_corrupt') from None
    return draft.snapshot

def read_history(actor,entry):
    from .workflow import blind
    if blind(actor,entry['packet']['id']):raise IngestionError('price_candidate_unavailable')
    packet=entry['packet'];result=[]
    for draft in PriceDraftRevision.objects.filter(occurrence_id=packet['occurrence_id'],candidate_key=packet['id']).select_related('actor','association').order_by('-revision'):
        try:
            authorized_revision(actor,draft.association_id)
            snapshot=checked_snapshot(draft)
            # Only same-source evidence can support a field; never leak old context.
            evidence_ids={f['evidence_id'] for f in snapshot['fields'].values() if f['evidence_id']}
            proofs=list(Evidence.objects.filter(pk__in=evidence_ids).select_related('occurrence__asset'))
            if len(proofs)!=len(evidence_ids) or any(str(p.occurrence_id)!=packet['occurrence_id'] for p in proofs):raise IngestionError('draft_corrupt')
        except IngestionError as e:
            if e.code=='catalog_unavailable':continue
            raise
        result.append(draft)
    return result

def field_proof(entry,field,evidence_id,locator):
    packet=entry['packet']
    try:proof=Evidence.objects.select_related('occurrence__asset').get(pk=identity(evidence_id))
    except Evidence.DoesNotExist:raise IngestionError('draft_field_evidence_required') from None
    if str(proof.occurrence_id)!=packet['occurrence_id'] or proof.locator.get('kind')=='file' or proof.extraction_version in REJECTED_VERSIONS:
        raise IngestionError('draft_field_evidence_required')
    if not isinstance(locator,dict):raise IngestionError('draft_field_evidence_required')
    native=next((f for f in packet['fields'] if f['key']==field),None)
    if native and packet['text_kind']=='original_saved_excel_cells':
        if str(proof.id)!=native['evidence_id'] or locator!=native['locator']:raise IngestionError('draft_field_evidence_required')
    elif packet['text_kind']=='visual_summary_not_verbatim':
        # Existing row crops can locate a manual observation, never confirm it.
        if str(proof.id)!=packet.get('ocr_evidence_id') or locator!=proof.locator or locator.get('page')!=packet['row_locator']['page']:
            raise IngestionError('draft_field_evidence_required')
    elif locator!=proof.locator:raise IngestionError('draft_field_evidence_required')
    return proof

def save_draft(actor,candidate_id,payload):
    if not isinstance(payload,dict) or set(payload)!=REQUEST_KEYS:raise IngestionError('draft_invalid_request')
    request=copy.deepcopy(payload);key=identity(request.pop('idempotency_key'))
    request['expected_revision_id']=identity(request['expected_revision_id'],True)
    if not isinstance(request['operation'],str) or not isinstance(request['field'],str) or request['operation'] not in ['value','issue'] or request['field'] not in EDIT_FIELDS or not isinstance(request['reason'],str) or not request['reason'].strip() or len(request['reason'])>5000 or not isinstance(request['base_sha256'],str) or not re.fullmatch('[0-9a-f]{64}',request['base_sha256']):
        raise IngestionError('draft_invalid_request')
    if request['operation']=='value':
        try:raw_value(request['field'],request['value'])
        except ValidationError:raise IngestionError('draft_invalid_value') from None
        request['evidence_id']=identity(request['evidence_id'])
    elif request['value'] is not None or request['evidence_id'] is not None or request['locator']!={}:raise IngestionError('draft_invalid_request')
    request={'schema':'T10-B2-save-v1','candidate_id':candidate_id,**request}
    try:digest=canonical_digest(request)
    except (ValueError,TypeError):raise IngestionError('draft_invalid_request') from None
    entry=authorized_candidate(actor,candidate_id);actor=fresh_actor(actor)
    if not can_edit(actor,entry):raise IngestionError('draft_unavailable')
    try:
        with transaction.atomic():
            source=SourceOccurrence.objects.select_for_update().get(pk=entry['packet']['occurrence_id'])
            # Acquire SQLite write lock before reading the expected head. No value changes.
            SourceOccurrence.objects.filter(pk=source.pk).update(registry_id=F('registry_id'))
            entry=authorized_candidate(actor,candidate_id)
            if not can_edit(actor,entry):raise IngestionError('draft_unavailable')
            packet=entry['packet']
            if request['base_sha256']!=canonical_digest(packet):raise IngestionError('draft_context_changed')
            with open_evidence(entry['proof'].id,user=actor,storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')):pass
            proof=field_proof(entry,request['field'],request['evidence_id'],request['locator']) if request['operation']=='value' else None
            if proof:
                with open_evidence(proof.id,user=actor,storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')):pass
            existing=PriceDraftRevision.objects.filter(actor=actor,idempotency_key=key).first()
            if existing:
                if existing.request_sha256!=digest:raise IngestionError('draft_idempotency_conflict')
                authorized_revision(actor,existing.association_id);checked_snapshot(existing)
                return existing
            previous=current_draft(packet)
            if previous:authorized_revision(actor,previous.association_id)
            if request['expected_revision_id']!=(str(previous.id) if previous else None):raise IngestionError('draft_stale_revision')
            snapshot=copy.deepcopy(checked_snapshot(previous)) if previous else initial_snapshot(packet)
            if snapshot['origin']!=packet:raise IngestionError('draft_context_changed')
            # A subsequent ordinary candidate edit cannot carry an old human confirmation.
            snapshot.pop('real_review',None)
            if request['operation']=='value':
                target=snapshot['fields'][request['field']]
                if target['value']==request['value']:raise IngestionError('draft_no_change')
                target.update(value=request['value'],state='unknown' if request['value'] is None else 'pending',
                    evidence_id=str(proof.id),locator=copy.deepcopy(request['locator']),reason=request['reason'])
            else:
                if len(snapshot['notes'])>=100:raise IngestionError('draft_notes_limit')
                snapshot['notes'].append({'field':request['field'],'reason':request['reason']})
            draft=PriceDraftRevision.objects.create(occurrence=source,candidate_key=candidate_id,association_id=packet['association']['revision_id'],
                revision=previous.revision+1 if previous else 1,supersedes=previous,actor=actor,idempotency_key=key,
                request=request,request_sha256=digest,snapshot=snapshot,snapshot_sha256=canonical_digest(snapshot))
            AuditEvent.objects.create(actor=actor,operation='price.draft.'+request['operation'],entity_type='PriceDraftRevision',entity_id=draft.id,
                idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,'T10-B2:'+str(actor.pk)+':'+key),payload={'request_sha256':digest,'field':request['field'],'business_approved':False,'published':False})
            return draft
    except IntegrityError:raise IngestionError('draft_stale_revision') from None
    except OperationalError:raise IngestionError('draft_busy') from None

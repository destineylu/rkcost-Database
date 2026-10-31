"""Evidence-backed historical unit references. No settlement or AI price generation."""
import copy
import uuid
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError, OperationalError
from django.db.models import F

from backend.core.models import (PriceLine, PriceRevision, ScopeZone, ReviewDecision,
    PricePublication, Evidence, ContractVersion, CaseCluster, AuditEvent, SourceGrant,
    DocumentLinkRevision, UNIT_IDS, STAGES, publication_blockers)
from backend.core.validation import canonical_digest
from backend.core.publication_policy import evidence_use_blockers
from backend.catalog.authority import checked_version, version_sources, proof_manifest, _proof, readable
from backend.catalog.authority_schema import SCHEMA as AUTH_SCHEMA
from backend.catalog.policy import fresh_actor, has_review_grants
from backend.ingestion.storage import IngestionError, LocalStorage
from .access import authorized_candidate
from .drafts import current_draft, checked_snapshot, can_edit, identity
from .draft_validation import EDIT_FIELDS, raw_value
from .mapping import FIELDS, NUMERIC, decimal_capacity, pointer_value

SCHEMA = 'T10-price-workflow-v1'
LOGICAL = {'name':'name', 'specification':'specification', 'unit_raw':'unit',
    'quantity_raw':'quantity', 'unit_price_raw':'price', 'amount_raw':'amount',
    'zone_candidate':'scope', 'stage':'stage', 'currency':'currency', 'tax_basis':'tax_basis',
    'supply_mode':'supply_mode', 'measurement_basis':'measurement_basis', 'business_date':'business_date'}
GENERIC_GAPS = {'contract_authority_pending', 'price_fields_not_reviewed',
    'independent_review_missing', 'price_not_approved'}


def fail(code):
    raise IngestionError('workflow_' + code)


def store():
    return LocalStorage(settings.WORKBENCH_ROOT / 'evidence')


def latest(candidate_id):
    return PriceRevision.objects.filter(input_key=candidate_id, source_snapshot__schema=SCHEMA).order_by('-created_at', '-revision').first()


def blind(actor, candidate_id):
    """Hide first labels and B2 edits, including direct history URLs, before second review."""
    actor = fresh_actor(actor)
    price = latest(candidate_id)
    if not actor or not price or not actor.has_perm('core.add_reviewdecision'):
        return False
    first = price.reviews.filter(slot='review_1').first()
    return bool(first and first.reviewer_id != actor.pk and not price.reviews.filter(
        slot='review_2').exists() and not PricePublication.objects.filter(price=price).exists())


def context(actor, candidate_id, *, review=False):
    entry = authorized_candidate(actor, candidate_id)
    packet = entry['packet']
    contract = ContractVersion.objects.select_related('primary_evidence__occurrence__asset').get(pk=packet['association']['contract_id'])
    checked_version(contract)
    if not readable(actor, contract): fail('unavailable')
    if review and not has_review_grants(fresh_actor(actor), version_sources(contract)): fail('unavailable')
    return entry, contract


def proofs_for(actor, contract):
    return list(Evidence.objects.filter(occurrence_id__in=version_sources(contract),
        extraction_method='source_preserving_parser').select_related('occurrence__asset').order_by('occurrence_id', 'key'))


def check_context(actor, entry, contract):
    packet = entry['packet']
    if contract.snapshot.get('schema') != AUTH_SCHEMA or contract.authority_state != 'confirmed' or not contract.applicability_confirmed:
        fail('authority_pending')
    checked_version(contract)
    if ContractVersion.objects.filter(cluster=contract.cluster, version__gt=contract.version).exists(): fail('authority_changed')
    if packet['text_kind'] != 'original_saved_excel_cells' or set(packet['gaps']) - GENERIC_GAPS or any(f['issues'] for f in packet['fields']):
        fail('source_issues')
    # Check every authority observation/source manifest, not just the primary paragraph.
    for source in contract.snapshot['content']['sources']:
        heads = list(DocumentLinkRevision.objects.filter(occurrence_id=source['occurrence_id'], next_revision__isnull=True))
        if len(heads) != 1 or heads[0].state != 'confirmed' or heads[0].contract_id != contract.id: fail('binding_changed')
        for manifest in source['proofs']:
            proof = Evidence.objects.select_related('occurrence__asset').get(pk=manifest['evidence_id'])
            if proof_manifest(proof) != manifest: fail('proof_changed')
            _proof(proof, actor, store(), True)
    _proof(entry['proof'], actor, store(), True)


def label_for(actor, entry, contract, fields, *, first=False):
    if not isinstance(fields, dict) or set(fields) != set(EDIT_FIELDS): fail('fields_required')
    result = {}
    source_ids = version_sources(contract)
    for key in EDIT_FIELDS:
        item = fields[key]
        if not isinstance(item, dict) or set(item) != {'value', 'evidence_id', 'locator'}: fail('fields_required')
        value = item['value']
        try: raw_value(key, value)
        except ValidationError: fail('invalid_value')
        optional_unknown = key in ['quantity_raw','amount_raw'] and value is None
        if not optional_unknown and (not isinstance(value, str) or not value.strip()): fail('unknown_field:' + key)
        if key in NUMERIC and not optional_unknown and decimal_capacity(value)['state'] != 'fits_28_10': fail('decimal_capacity')
        proof_id = identity(item['evidence_id'])
        proof = Evidence.objects.select_related('occurrence__asset').filter(pk=proof_id).first()
        if not proof or proof.occurrence_id not in source_ids or evidence_use_blockers(proof_id, contract.id, actor, prefix='field'):
            fail('field_evidence')
        _proof(proof, actor, store(), True)
        native = next((f for f in entry['packet']['fields'] if f['key'] == key), None)
        if native:
            if proof_id != native['evidence_id'] or item['locator'] != native['locator']: fail('field_locator')
            # A new positive reference must exactly preserve clean original cells.
            # Different second readings are recorded as disagreements, never overwrite the price.
            original_value = native['source_text']
            if key in ['quantity_raw','amount_raw'] and original_value=='':original_value=None
            if first and value != original_value: fail('original_value_differs')
        elif item['locator'] != proof.locator:
            # Context may point to an exact cell inside a parsed row, never an invented range.
            from backend.core.models import ExtractionSnapshot
            extraction = ExtractionSnapshot.objects.get(pk=proof.raw_observation['extraction_id'])
            row = pointer_value(extraction.payload,proof.raw_observation['payload_pointer'])
            cell = row.get('cells',{}).get(item['locator'].get('cell_range'))
            if not cell or cell['locator'] != item['locator'] or cell.get('formula') is not None: fail('field_locator')
            if first and cell.get('value') != value: fail('original_value_differs')
        result[key] = {'value':value, 'evidence_id':proof_id, 'locator':copy.deepcopy(item['locator'])}
    values = {k:v['value'] for k,v in result.items()}
    if values['unit_raw'] not in dict(UNIT_IDS) or values['stage'] not in dict(STAGES): fail('invalid_unit_or_stage')
    if values['currency'] != 'CNY' or values['tax_basis'] not in ['included','excluded'] or values['supply_mode'] not in ['contractor_supplied','owner_supplied','mixed']:
        fail('invalid_basis')
    if values['measurement_basis'] in ['unknown','not_confirmed']: fail('invalid_basis')
    try: observed_date = date.fromisoformat(values['business_date'])
    except ValueError: fail('invalid_date')
    if not contract.validity_from <= observed_date <= contract.validity_to: fail('date_outside_authority')
    if first:
        observations = contract.snapshot['content']['request']['observations']
        for key, authority_key in [('zone_candidate','scope'),('tax_basis','tax_basis'),('supply_mode','supply_mode')]:
            if values[key] != observations[authority_key]['value']: fail('authority_basis_differs')
        if Decimal(values['unit_price_raw']) <= 0 or any(values[k] is not None and Decimal(values[k])<0 for k in ['quantity_raw','amount_raw']):
            fail('unsupported_negative_or_zero_price')
    return {'schema':SCHEMA, 'fields':result}


def model_values(label, contract):
    v = {k:f['value'] for k,f in label['fields'].items()}
    return dict(name_raw=v['name'], specification_raw=v['specification'], name_candidate=v['name'],
        specification_candidate=v['specification'], text_kind='original_saved_excel_cells', stage=v['stage'],
        unit_raw=v['unit_raw'], unit_id=v['unit_raw'], quantity_basis_kind='contract_attachment_not_completed_work',
        quantity_raw=v['quantity_raw'], quantity_value=Decimal(v['quantity_raw']) if v['quantity_raw'] is not None else None, unit_price_raw=v['unit_price_raw'],
        unit_price_value=Decimal(v['unit_price_raw']), amount_raw=v['amount_raw'], amount_value=Decimal(v['amount_raw']) if v['amount_raw'] is not None else None,
        currency=v['currency'], tax_basis=v['tax_basis'], supply_mode=v['supply_mode'], measurement_basis=v['measurement_basis'],
        pricing_mode=contract.pricing_mode, business_date=date.fromisoformat(v['business_date']), business_date_kind='contract',
        scope={'description':v['zone_candidate']},
        field_evidence={**{LOGICAL[k]:f['evidence_id'] for k,f in label['fields'].items() if f['value'] is not None}, 'authority':str(contract.primary_evidence_id)},
        field_states={**{LOGICAL[k]:'confirmed' if f['value'] is not None else 'unknown' for k,f in label['fields'].items()},'authority':'confirmed'}, blocking_issues=[])


def authorized_price(actor, price_id):
    price = PriceRevision.objects.select_related('line__contract__primary_evidence__occurrence__asset',
        'primary_evidence__occurrence__asset').filter(pk=identity(price_id)).first()
    if not price or price.source_snapshot.get('schema') != SCHEMA or not readable(actor, price.line.contract): fail('unavailable')
    if not SourceGrant.objects.filter(user=fresh_actor(actor), occurrence=price.primary_evidence.occurrence, revoked_at__isnull=True).exists(): fail('unavailable')
    return price


def check_price(actor, price):
    price.refresh_from_db()
    snap = price.source_snapshot
    if canonical_digest(snap) != price.snapshot_sha256: fail('snapshot_corrupt')
    entry, contract = context(actor, price.input_key)
    check_context(actor, entry, contract)
    if contract.id != price.line.contract_id or canonical_digest(contract.snapshot) != snap['contract_sha256'] or entry['packet'] != snap['origin']:
        fail('context_changed')
    draft = current_draft(entry['packet'])
    if (str(draft.id) if draft else None) != snap['draft_id'] or (draft.snapshot_sha256 if draft else None) != snap['draft_sha256']:
        fail('draft_changed')
    if draft and (checked_snapshot(draft)['origin'] != entry['packet'] or draft.snapshot['notes']): fail('draft_issues')
    if latest(price.input_key).id != price.id: fail('revision_superseded')
    if str(price.primary_evidence_id) != entry['packet']['source_evidence_id']: fail('snapshot_corrupt')
    values = model_values(snap['label'], contract)
    if any(getattr(price, k) != v for k,v in values.items()): fail('snapshot_corrupt')
    if price.line.source_line_key != price.input_key or price.line.zone.contract_id != contract.id or price.line.zone.scope != price.scope: fail('snapshot_corrupt')
    if set(str(p) for p in price.supporting_evidence.values_list('id',flat=True)) != set(snap['proofs']): fail('snapshot_corrupt')
    for proof_id, manifest in snap['proofs'].items():
        proof = Evidence.objects.select_related('occurrence__asset').get(pk=proof_id)
        if proof_manifest(proof) != manifest: fail('proof_changed')
        if evidence_use_blockers(proof_id, contract.id, actor, prefix='field'): fail('field_evidence')
        _proof(proof, actor, store(), True)
    return entry, contract


def permission(actor, contract, code):
    actor = fresh_actor(actor)
    if not actor or not actor.has_perm(code) or not has_review_grants(actor, version_sources(contract)): fail('unavailable')
    return actor


def receipt(actor, key, operation, request):
    key = uuid.uuid5(uuid.NAMESPACE_URL, 'T10-workflow:' + str(actor.pk) + ':' + identity(key))
    existing = AuditEvent.objects.filter(idempotency_key=key).first()
    digest = canonical_digest(request)
    if existing and (existing.operation != operation or existing.payload.get('request_sha256') != digest): fail('idempotency_conflict')
    return key, digest, existing


def audit(actor, key, digest, operation, obj):
    AuditEvent.objects.create(actor=actor, operation=operation, entity_type=type(obj).__name__, entity_id=obj.pk,
        idempotency_key=key, payload={'request_sha256':digest, 'purpose':'historical_unit_reference', 'settlement_approved':False})


def lock(contract):
    CaseCluster.objects.select_for_update().get(pk=contract.cluster_id)
    CaseCluster.objects.filter(pk=contract.cluster_id).update(name=F('name'))
    # Authority writes acquire the same cluster lock. Source relation writes lock sources.
    from backend.core.models import SourceOccurrence
    list(SourceOccurrence.objects.select_for_update().filter(pk__in=version_sources(contract)).order_by('id'))


def reason(value):
    if not isinstance(value,str) or not value.strip() or len(value)>5000: fail('reason_required')


def submit(actor, candidate_id, payload):
    if not isinstance(payload,dict) or set(payload) != {'fields','reason','checked','base_sha256','expected_price_id','expected_draft_id','idempotency_key'}: fail('invalid_request')
    if payload['checked'] is not True: fail('explicit_check_required')
    reason(payload['reason'])
    entry, contract = context(actor, candidate_id, review=True)
    actor = permission(actor, contract, 'core.add_pricedraftrevision')
    try:
        with transaction.atomic():
            lock(contract)
            entry, contract = context(actor, candidate_id, review=True)
            actor = permission(actor, contract, 'core.add_pricedraftrevision')
            check_context(actor, entry, contract)
            if blind(actor,candidate_id): fail('blind_review_required')
            if not can_edit(actor,entry): fail('unavailable')
            if payload['base_sha256'] != canonical_digest(entry['packet']): fail('context_changed')
            key,digest,old = receipt(actor,payload['idempotency_key'],'price.workflow.submit', {'candidate_id':candidate_id,**payload})
            if old:
                result = authorized_price(actor,old.entity_id);check_price(actor,result);return result
            previous = latest(candidate_id)
            draft = current_draft(entry['packet'])
            if payload['expected_price_id'] != (str(previous.id) if previous else None) or payload['expected_draft_id'] != (str(draft.id) if draft else None): fail('stale_revision')
            if draft and (checked_snapshot(draft)['origin'] != entry['packet'] or draft.snapshot['notes']): fail('draft_issues')
            if previous and not previous.reviews.filter(slot='review_2').exists(): fail('second_review_required')
            label = label_for(actor,entry,contract,payload['fields'],first=True)
            manifests = {p:proof_manifest(Evidence.objects.select_related('occurrence__asset').get(pk=p))
                for p in {f['evidence_id'] for f in label['fields'].values()} | {str(contract.primary_evidence_id)}}
            snap = {'schema':SCHEMA,'label':label,'origin':copy.deepcopy(entry['packet']), 'proofs':manifests,
                'contract_sha256':canonical_digest(contract.snapshot), 'draft_id':str(draft.id) if draft else None,
                'draft_sha256':draft.snapshot_sha256 if draft else None,'submitter_id':actor.pk,'reason':payload['reason'],
                'request_sha256':digest,'purpose':'historical_unit_reference','settlement_approved':False}
            zone,_ = ScopeZone.objects.get_or_create(contract=contract,key=canonical_digest(model_values(label,contract)['scope']),
                defaults={'scope':model_values(label,contract)['scope'],'evidence_id':label['fields']['zone_candidate']['evidence_id']})
            line,_ = PriceLine.objects.get_or_create(contract=contract,source_line_key=candidate_id,defaults={'zone':zone})
            line_previous = line.revisions.order_by('-revision').first()
            if line.zone.scope != zone.scope: fail('scope_change_requires_new_line')
            result = PriceRevision.objects.create(line=line,revision=line_previous.revision+1 if line_previous else 1,
                supersedes=line_previous,input_key=candidate_id,primary_evidence=entry['proof'],source_snapshot=snap,
                snapshot_sha256=canonical_digest(snap),**model_values(label,contract))
            result.supporting_evidence.set(manifests)
            ReviewDecision.objects.create(price=result,reviewer=actor,slot='review_1',outcome='accept',label=label,
                label_sha256=canonical_digest(label),reason=payload['reason'],evidence=entry['proof'])
            audit(actor,key,digest,'price.workflow.submit',result)
            return result
    except ValidationError: fail('invalid_model_value')
    except (IntegrityError,OperationalError): fail('busy_or_stale')


def check_reviews(price):
    first = price.reviews.filter(slot='review_1',round=1).first()
    second = price.reviews.filter(slot='review_2',round=1).first()
    if not first or first.outcome!='accept' or first.label!=price.source_snapshot['label'] or first.reviewer_id != price.source_snapshot['submitter_id']: fail('reviews_corrupt')
    for decision in price.reviews.all():
        if canonical_digest(decision.label) != decision.label_sha256 or decision.round != 1: fail('reviews_corrupt')
        code = 'core.add_pricedraftrevision' if decision.slot=='review_1' else 'core.add_reviewdecision'
        actor = permission(decision.reviewer,price.line.contract,code)
        proof = Evidence.objects.select_related('occurrence__asset').get(pk=decision.evidence_id)
        if evidence_use_blockers(proof.id,price.line.contract_id,actor,prefix='review'): fail('field_evidence')
        _proof(proof,actor,store(),True)
    if second and first.reviewer_id==second.reviewer_id: fail('independent_people_required')
    return first,second


def act(actor, price_id, payload):
    if not isinstance(payload,dict) or set(payload) != {'action','outcome','fields','reason','checked','expected_sha256','idempotency_key'}: fail('invalid_request')
    if payload['action'] not in ['second','arbitration','publish']: fail('invalid_request')
    if payload['outcome'] not in ['accept','reject','needs_evidence'] or payload['checked'] is not True: fail('explicit_check_required')
    reason(payload['reason'])
    price = authorized_price(actor,price_id)
    code = 'core.publish_price' if payload['action']=='publish' else 'core.add_reviewdecision'
    actor = permission(actor,price.line.contract,code)
    try:
        with transaction.atomic():
            lock(price.line.contract)
            price = authorized_price(actor,price_id)
            actor = permission(actor,price.line.contract,code)
            entry,contract = check_price(actor,price)
            if payload['expected_sha256'] != price.snapshot_sha256: fail('stale_revision')
            first,second = check_reviews(price)
            op = 'price.workflow.' + payload['action']
            key,digest,old = receipt(actor,payload['idempotency_key'],op,{'price_id':str(price.id),**payload})
            if old:
                model = PricePublication if payload['action']=='publish' else ReviewDecision
                return model.objects.get(pk=old.entity_id)
            if PricePublication.objects.filter(price=price).exists(): fail('already_published')
            if payload['action']=='second':
                if actor.pk==first.reviewer_id: fail('independent_people_required')
                if second: fail('review_slot_used')
                label = label_for(actor,entry,contract,payload['fields']) if payload['outcome']=='accept' else {'schema':SCHEMA,'outcome':payload['outcome']}
                obj = ReviewDecision.objects.create(price=price,reviewer=actor,slot='review_2',outcome=payload['outcome'],
                    label=label,label_sha256=canonical_digest(label),reason=payload['reason'],evidence=entry['proof'])
            else:
                if not second or second.outcome!='accept': fail('accepted_second_required')
                if actor.pk in [first.reviewer_id,second.reviewer_id]: fail('independent_people_required')
                arbitration = price.reviews.filter(slot='arbitration',round=1).first()
                if payload['action']=='arbitration':
                    permission(actor,contract,'core.publish_price')
                    if first.label_sha256==second.label_sha256 or arbitration: fail('arbitration_not_available')
                    if payload['outcome']!='accept' or payload['fields']!={}: fail('arbitration_requires_sealed_price')
                    obj = ReviewDecision.objects.create(price=price,reviewer=actor,slot='arbitration',outcome='accept',
                        label=first.label,label_sha256=first.label_sha256,reason=payload['reason'],evidence=entry['proof'])
                else:
                    if payload['fields']!={} or payload['outcome']!='accept': fail('invalid_request')
                    if first.label_sha256!=second.label_sha256:
                        if not arbitration or arbitration.outcome!='accept' or arbitration.label!=first.label or arbitration.reviewer_id in [first.reviewer_id,second.reviewer_id]: fail('arbitration_required')
                        permission(arbitration.reviewer,contract,'core.publish_price')
                    blockers = publication_blockers(price,actor)
                    if blockers: fail('publication_blocked:' + blockers[0])
                    scope = {'purpose':'historical_unit_reference','scope':price.scope,'currency':price.currency,
                        'tax_basis':price.tax_basis,'supply_mode':price.supply_mode,'measurement_basis':price.measurement_basis,
                        'stage':price.stage,'business_date':price.business_date.isoformat(),'contract_id':str(contract.id),
                        'validity_from':contract.validity_from.isoformat(),'validity_to':contract.validity_to.isoformat(),
                        'reason':payload['reason'],'settlement_approved':False}
                    obj = PricePublication.objects.create(price=price,review_1=first,review_2=second,arbitration=arbitration,
                        approver=actor,approved_scope=scope,authority_evidence=contract.primary_evidence,
                        approved_snapshot_sha256=price.snapshot_sha256)
            audit(actor,key,digest,op,obj)
            return obj
    except ValidationError: fail('invalid_model_value')
    except (IntegrityError,OperationalError): fail('busy_or_stale')


def reference_state(actor, price):
    """Read paths also revalidate. Historic receipts are never claims of current usability."""
    publication = PricePublication.objects.filter(price=price).first()
    try:
        check_price(actor,price)
        first,second = check_reviews(price)
        if not publication: return {'usable':False,'code':'workflow_not_published'}
        permission(publication.approver,price.line.contract,'core.publish_price')
        publication.full_clean()
        if publication.approved_scope.get('purpose')!='historical_unit_reference' or publication.approved_scope.get('settlement_approved') is not False: fail('publication_corrupt')
        if first!=publication.review_1 or second!=publication.review_2: fail('reviews_corrupt')
        expected = {'scope':price.scope,'currency':price.currency,'tax_basis':price.tax_basis,
            'supply_mode':price.supply_mode,'measurement_basis':price.measurement_basis,'stage':price.stage,
            'business_date':price.business_date.isoformat(),'contract_id':str(price.line.contract_id),
            'validity_from':price.line.contract.validity_from.isoformat(),'validity_to':price.line.contract.validity_to.isoformat()}
        if publication.approved_snapshot_sha256!=price.snapshot_sha256 or publication.authority_evidence_id!=price.line.contract.primary_evidence_id or any(publication.approved_scope.get(k)!=v for k,v in expected.items()): fail('publication_corrupt')
        if first.label_sha256!=second.label_sha256:
            a=publication.arbitration
            if not a or a.label!=first.label or a.reviewer_id in [first.reviewer_id,second.reviewer_id]: fail('reviews_corrupt')
            permission(a.reviewer,price.line.contract,'core.publish_price')
        return {'usable':True,'code':None}
    except (IngestionError,ValidationError,KeyError,ValueError,TypeError,AttributeError) as exc:
        return {'usable':False,'code':exc.code if isinstance(exc,IngestionError) else 'workflow_integrity_failed'}

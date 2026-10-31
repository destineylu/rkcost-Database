"""T12 deterministic parsing and immutable confirmation workflow."""
import re
import uuid
from copy import deepcopy
from django.db import transaction
from django.utils import timezone
from backend.core.models import T12Request, T12RequestRevision, AuditEvent
from backend.core.validation import canonical_digest

UNKNOWN = None
UNIT_MAP = {'㎡': 'm2', 'm²': 'm2', 'm2': 'm2', '台': 'equipment', '个': 'item', '套': 'set', '米': 'm', 'm': 'm'}
ITEM_SPLIT = re.compile(r'\s*[，,；;]\s*')
NUMBER = re.compile(r'(?P<prefix>约|大约)?\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>㎡|m²|m2|台|个|套|米|m)?\s*(?P<suffix>左右)?')
SNAPSHOT_KEYS = {'schema', 'raw_text', 'project', 'building', 'floor', 'location', 'request_type',
                 'project_type', 'area', 'area_unit', 'approximate', 'notes', 'work_items'}
ITEM_KEYS = {'description', 'normalized_observation', 'quantity', 'unit', 'approximate', 'specification',
             'material_or_equipment_observation', 'supply_mode', 'process_or_workmanship_observation'}


def parse_request(raw_text):
    text = (raw_text or '').strip()
    if not text or len(text) > 2000:
        raise ValueError('request_text_invalid')
    building = re.search(r'([A-ZＡ-Ｚ])座', text, re.I)
    floor = re.search(r'(\d+)\s*层', text)
    project = re.search(r'(装修恢复|装修|维修|拆除|新建)', text)
    area = re.search(r'(?P<prefix>约|大约)?\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>㎡|m²|m2)\s*(?P<suffix>左右)?', text, re.I)
    items = []
    for part in ITEM_SPLIT.split(text):
        match = next((m for m in NUMBER.finditer(part) if not (m.group('unit') is None and part[m.end():].startswith('层'))), None)
        if not match:
            continue
        unit = UNIT_MAP.get(match.group('unit')) if match.group('unit') else UNKNOWN
        desc = part[:match.start()].strip() or part.strip()
        desc = re.sub(r'^[A-ZＡ-Ｚ]座\s*\d+\s*层', '', desc, flags=re.I).strip()
        if not re.search(r'(拆除|新建|更换|恢复|安装|铺设|施工)', desc):
            continue
        items.append({'description': desc, 'normalized_observation': desc,
            'quantity': match.group('value'), 'unit': unit,
            'approximate': bool(match.group('prefix') or match.group('suffix')), 'specification': UNKNOWN,
            'material_or_equipment_observation': UNKNOWN, 'supply_mode': UNKNOWN,
            'process_or_workmanship_observation': UNKNOWN})
    project_value = project.group(1) if project else UNKNOWN
    return {'schema': 'T12-confirmed-request-v1', 'raw_text': text, 'project': UNKNOWN,
        'building': building.group(1).upper() + '座' if building else UNKNOWN,
        'floor': int(floor.group(1)) if floor else UNKNOWN, 'location': UNKNOWN,
        'request_type': project_value, 'project_type': project_value,
        'area': area.group('value') if area else UNKNOWN,
        'area_unit': UNIT_MAP.get(area.group('unit')) if area else UNKNOWN,
        'approximate': bool(area and (area.group('prefix') or area.group('suffix'))), 'notes': UNKNOWN, 'work_items': items}


def owned_request(actor, request_id):
    return T12Request.objects.get(pk=request_id, actor=actor)


def validate_snapshot(snapshot):
    if not isinstance(snapshot, dict) or set(snapshot) != SNAPSHOT_KEYS or snapshot.get('schema') != 'T12-confirmed-request-v1':
        raise ValueError('request_snapshot_invalid')
    if not isinstance(snapshot.get('work_items'), list) or not isinstance(snapshot.get('approximate'), bool):
        raise ValueError('request_snapshot_invalid')
    for item in snapshot['work_items']:
        if not isinstance(item, dict) or set(item) != ITEM_KEYS or not isinstance(item['approximate'], bool):
            raise ValueError('request_work_item_invalid')
        if item['unit'] is not None and item['unit'] not in set(UNIT_MAP.values()):
            raise ValueError('request_unit_invalid')
        if item['quantity'] is not None and not re.fullmatch(r'\d+(?:\.\d+)?', str(item['quantity'])):
            raise ValueError('request_quantity_invalid')
    return snapshot


@transaction.atomic
def create_request(actor, raw_text):
    snapshot = parse_request(raw_text)
    req = T12Request.objects.create(actor=actor, raw_text=snapshot['raw_text'])
    rev = T12RequestRevision.objects.create(request=req, revision=1, snapshot=snapshot,
        snapshot_sha256=canonical_digest(snapshot))
    AuditEvent.objects.create(actor=actor, operation='t12.request.create', entity_type='T12Request', entity_id=req.id,
        idempotency_key=uuid.uuid4(), payload={'revision_id': str(rev.id)})
    return req, rev


@transaction.atomic
def create_manual_request(actor):
    snapshot = {'schema': 'T12-confirmed-request-v1', 'raw_text': '', 'project': UNKNOWN,
        'building': UNKNOWN, 'floor': UNKNOWN, 'location': UNKNOWN, 'request_type': UNKNOWN,
        'project_type': UNKNOWN, 'area': UNKNOWN, 'area_unit': UNKNOWN, 'approximate': False,
        'notes': UNKNOWN, 'work_items': []}
    validate_snapshot(snapshot)
    req = T12Request.objects.create(actor=actor, raw_text='')
    rev = T12RequestRevision.objects.create(request=req, revision=1, snapshot=snapshot,
        snapshot_sha256=canonical_digest(snapshot))
    AuditEvent.objects.create(actor=actor, operation='t12.request.manual_create', entity_type='T12Request', entity_id=req.id,
        idempotency_key=uuid.uuid4(), payload={'revision_id': str(rev.id)})
    return req, rev


@transaction.atomic
def revise_request(actor, request_id, snapshot, *, confirm=False):
    req = owned_request(actor, request_id)
    previous = req.revisions.order_by('-revision').first()
    data = deepcopy(snapshot)
    validate_snapshot(data)
    data['schema'] = 'T12-confirmed-request-v1'
    state = 'confirmed' if confirm else 'draft'
    now = timezone.now() if confirm else None
    rev = T12RequestRevision.objects.create(request=req, revision=previous.revision + 1,
        supersedes=previous, state=state, snapshot=data, snapshot_sha256=canonical_digest(data),
        confirmed_by=actor if confirm else None, confirmed_at=now)
    req.current_revision = rev.revision
    req.status = state
    req.save(update_fields=['current_revision', 'status'])
    AuditEvent.objects.create(actor=actor, operation='t12.request.' + ('confirm' if confirm else 'revise'),
        entity_type='T12RequestRevision', entity_id=rev.id, expected_version=previous.revision,
        idempotency_key=uuid.uuid4(), payload={'request_id': str(req.id), 'revision': rev.revision,
                                                'snapshot_sha256': rev.snapshot_sha256})
    return rev


@transaction.atomic
def create_gap_draft(actor, request_id, base_revision, base_snapshot_sha256):
    """Fork exactly the current confirmed snapshot for T16.5 handoff."""
    req = T12Request.objects.select_for_update().filter(actor=actor, pk=request_id).first()
    if not req:
        raise ValueError('t12_request_unavailable')
    try:
        base_revision = int(base_revision)
    except (TypeError, ValueError):
        raise ValueError('t16_5_base_revision_invalid') from None
    base = req.revisions.filter(revision=base_revision).first()
    latest = req.revisions.order_by('-revision').first()
    if (req.status != 'confirmed' or not base or base.state != 'confirmed' or not base.confirmed_by_id or not base.confirmed_at
            or latest.id != base.id or req.current_revision != base.revision
            or base.snapshot_sha256 != base_snapshot_sha256
            or base.snapshot_sha256 != canonical_digest(base.snapshot)):
        raise ValueError('t16_5_stale_base')
    snapshot = deepcopy(base.snapshot)
    rev = T12RequestRevision.objects.create(request=req, revision=base.revision + 1,
        supersedes=base, state='draft', snapshot=snapshot,
        snapshot_sha256=canonical_digest(snapshot))
    req.current_revision = rev.revision
    req.status = 'draft'
    req.save(update_fields=['current_revision', 'status'])
    AuditEvent.objects.create(actor=actor, operation='t12.request.gap_handoff',
        entity_type='T12RequestRevision', entity_id=rev.id, expected_version=base.revision,
        idempotency_key=uuid.uuid4(), payload={'request_id': str(req.id),
            'base_revision': base.revision, 'base_snapshot_sha256': base.snapshot_sha256,
            'revision': rev.revision, 'snapshot_sha256': rev.snapshot_sha256})
    return rev


def confirmed_request_snapshot(actor, request_id, revision=None):
    req = owned_request(actor, request_id)
    query = req.revisions
    rev = query.get(revision=revision) if revision is not None else query.order_by('-revision').first()
    if not rev or rev.state != 'confirmed' or not rev.confirmed_by_id or not rev.confirmed_at:
        raise ValueError('t12_confirmed_snapshot_required')
    if rev.snapshot_sha256 != canonical_digest(rev.snapshot):
        raise ValueError('t12_confirmed_snapshot_corrupt')
    return deepcopy(rev.snapshot)

"""Storage contracts. They do not approve prices or calculate settlement amounts."""
import hashlib
import json
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode('utf8')).hexdigest()


def json_object(value):
    if not isinstance(value, dict):
        raise ValidationError('JSON object required')


def issue_list(value):
    if not isinstance(value, list) or any(not isinstance(v, str) or not v for v in value):
        raise ValidationError('List of nonempty issue IDs required')


def typed_attributes(value):
    json_object(value)
    for name, record in value.items():
        if not isinstance(record, dict) or record.get('state') not in ['unknown', 'suggested', 'confirmed', 'conflicted']:
            raise ValidationError(f'{name}: value/state/provenance record required')
        if record['state'] == 'unknown' and record.get('value') is not None:
            raise ValidationError(f'{name}: unknown must be null')
        if record['state'] == 'confirmed' and (record.get('value') is None or not record.get('provenance')):
            raise ValidationError(f'{name}: confirmed value needs provenance')


def locator_contract(value):
    json_object(value)
    if value.get('kind') == 'file':
        if set(value) != {'kind'}:
            raise ValidationError('Whole-file locator has no page/cell assertion')
    elif value.get('kind') == 'pdf':
        if type(value.get('page')) is not int or value['page'] < 1:
            raise ValidationError('PDF page must be a positive integer')
    elif value.get('kind') == 'excel':
        if not value.get('worksheet') or not value.get('cell_range'):
            raise ValidationError('Excel worksheet/cell_range required')
    elif value.get('kind') == 'body':
        if not value.get('block'):
            raise ValidationError('Body block locator required')
    else:
        raise ValidationError('Unsupported evidence locator')


def exact_decimal(raw):
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ValidationError('Decimal must be a string or null, never a float/bool')
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValidationError('Invalid decimal')
    if not value.is_finite():
        raise ValidationError('Finite decimal required')
    return value


def quantity_contract(value, state, actor_id=None, at=None, evidence_id=None, zero_reason=None):
    if state == 'unknown':
        if value is not None:
            raise ValidationError('Unknown quantity must be null')
        return
    if value is None:
        raise ValidationError('Quantity/state conflict')
    if state == 'confirmed_zero':
        if value != 0 or not all([actor_id, at, evidence_id, zero_reason]):
            raise ValidationError('Confirmed zero needs zero/reason/actor/time/measurement evidence')
    elif state == 'confirmed':
        if value <= 0 or not all([actor_id, at, evidence_id]):
            raise ValidationError('Positive confirmed quantity needs actor/time/measurement evidence; adjustments use a separate future approval path')
    elif state == 'provided_unconfirmed' and value == 0:
        # Stored proposed zero is allowed, but does not become confirmed or usable.
        return

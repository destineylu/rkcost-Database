"""Raw candidate snapshots only. Nothing here produces an approved price."""
import re
import uuid
from django.core.exceptions import ValidationError
from backend.core.validation import locator_contract
from .mapping import FIELDS,NUMERIC,decimal_capacity

CONTEXT={'zone_candidate':'范围','stage':'价格阶段','currency':'币种','tax_basis':'税口径','supply_mode':'供材口径',
    'measurement_basis':'计量口径','business_date':'业务日期'}
EDIT_FIELDS={**FIELDS,**CONTEXT}

def raw_value(key,value):
    if key not in EDIT_FIELDS or (value is not None and (not isinstance(value,str) or len(value)> (120 if key in NUMERIC else 5000) or '\x00' in value)):
        raise ValidationError('Invalid raw draft value')
    if key in NUMERIC and value not in [None,''] and decimal_capacity(value)['state']=='invalid_syntax':
        raise ValidationError('Use a plain finite decimal string or unknown; no scientific notation')
    return value

def snapshot_contract(snapshot):
    if not isinstance(snapshot,dict) or snapshot.get('schema')!='T10-B2-draft-v1' or snapshot.get('business_approved') is not False or snapshot.get('publishable') is not False:
        raise ValidationError('Draft cannot approve or publish a price')
    fields=snapshot.get('fields');origin=snapshot.get('origin');notes=snapshot.get('notes')
    if not isinstance(origin,dict) or not isinstance(fields,dict) or set(fields)!=set(EDIT_FIELDS) or not isinstance(notes,list):
        raise ValidationError('Complete raw draft structure required')
    for key,field in fields.items():
        if not isinstance(field,dict) or not {'value','state','evidence_id','locator','reason'}.issubset(field):raise ValidationError('Field provenance required')
        raw_value(key,field['value'])
        if field['state'] not in ['unknown','pending'] or (field['value'] is None)!=(field['state']=='unknown'):
            raise ValidationError('Draft fields stay unknown or pending')
        if not isinstance(field['locator'],dict):raise ValidationError('Draft locator required')
        if field['evidence_id'] is not None:
            try:uuid.UUID(field['evidence_id'])
            except (ValueError,TypeError,AttributeError):raise ValidationError('Draft evidence must be a UUID') from None
            if field['locator'].get('kind')=='file':raise ValidationError('A whole file is not field evidence')
            locator_contract(field['locator'])
        if field['reason'] is not None and (not isinstance(field['reason'],str) or not field['reason'].strip() or len(field['reason'])>5000):raise ValidationError('Invalid field reason')
    for note in notes:
        if not isinstance(note,dict) or note.get('field') not in EDIT_FIELDS or not isinstance(note.get('reason'),str) or not note['reason'].strip():raise ValidationError('Issue note required')
    if 'real_review' in snapshot:
        from .real_loop import review_contract
        review_contract(snapshot['real_review'])

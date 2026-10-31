"""Small executable T03 specification. It never returns prices or totals."""
import json
import unicodedata
from decimal import Decimal, InvalidOperation
from datetime import date
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]

def load(name):
    text=(ROOT/'docs/domain'/name).read_text(encoding='utf8')
    return json.loads('\n'.join(line for line in text.splitlines() if not line.startswith('#')))

UNITS=load('units.yaml')
TAXONOMY=load('taxonomy.yaml')
BY_UNIT={u['id']:u for u in UNITS['units']}
ALIASES={unicodedata.normalize('NFKC',a).strip():u['id'] for u in UNITS['units'] for a in u['aliases']}
FAMILIES={f['id']:f for f in TAXONOMY['work_families']}

def normalize_unit(raw):
    if not isinstance(raw,str):return None
    return ALIASES.get(unicodedata.normalize('NFKC',raw).strip())

def decimal_value(raw):
    if not isinstance(raw,str):raise ValueError('decimal string required; floats/bools are not facts')
    try:value=Decimal(raw)
    except InvalidOperation:raise ValueError('invalid decimal')
    if not value.is_finite():raise ValueError('non-finite value')
    return value

def convert_quantity(raw,from_unit,to_unit):
    """Exact arithmetic; no hourly-workday, scope or unit-price conversion."""
    a,b=normalize_unit(from_unit),normalize_unit(to_unit)
    if a is None or b is None:raise ValueError('unknown unit')
    left,right=BY_UNIT[a],BY_UNIT[b]
    if left['dimension']!=right['dimension'] or left['semantic_family']!=right['semantic_family']:
        raise ValueError('cross-dimension or cross-scope conversion requires approved parameters')
    return decimal_value(raw)*Decimal(left['factor_to_family_base'])/Decimal(right['factor_to_family_base'])

def quantity_check(raw,state,unit,*,zero_reason=None,confirmer=None,approved_adjustment=False,fractional_count_approved=False):
    if state not in UNITS['quantity_states']:return 'reject_invalid_state'
    if raw is None:return 'needs_quantity' if state=='unknown' else 'reject_state_value_conflict'
    if state=='unknown':return 'reject_state_value_conflict'
    try:value=decimal_value(raw)
    except ValueError:return 'reject_invalid_number'
    uid=normalize_unit(unit)
    if uid is None:return 'needs_unit'
    if state=='conflicted':return 'needs_conflict_resolution'
    if value<0 and not approved_adjustment:return 'reject_negative_quantity'
    if state=='confirmed_zero':
        return 'confirmed_zero' if value==0 and zero_reason and confirmer else 'reject_invalid_zero_confirmation'
    if value==0:return 'needs_zero_confirmation'
    if state!='confirmed' or not confirmer:return 'needs_quantity_confirmation'
    if BY_UNIT[uid]['dimension']=='count' and value!=value.to_integral_value() and not fractional_count_approved:
        return 'needs_fractional_count_confirmation'
    return 'confirmed_quantity'

def compatibility(request,candidate):
    """Hard compatibility only. A compatible candidate is still not a usable price."""
    rejected=[];missing=[]
    if candidate.get('access_allowed') is not True:rejected.append('M01:permission')
    if len(candidate.get('price_fact_versions',[]))!=1:rejected.append('M13:single_price_version')
    for key in ['business_category','profession','work_family']:
        if request.get(key) is None or candidate.get(key) is None:missing.append(key)
        elif request[key]!=candidate[key]:rejected.append('M02/M06:'+key)
    family=request.get('work_family')
    if family and family not in FAMILIES:rejected.append('M05:unknown_family')
    allowed=request.get('allowed_price_stages')
    if not allowed:missing.append('allowed_price_stages')
    elif candidate.get('stage') not in allowed:rejected.append('M03:stage')
    a,b=normalize_unit(request.get('unit')),normalize_unit(candidate.get('unit'))
    if not a or not b:missing.append('unit')
    elif (BY_UNIT[a]['dimension'],BY_UNIT[a]['semantic_family'])!=(BY_UNIT[b]['dimension'],BY_UNIT[b]['semantic_family']):
        rejected.append('M04:unit')
    for key in FAMILIES.get(family,{}).get('required_for_compatible_match',[]):
        x,y=request.get('attributes',{}).get(key),candidate.get('attributes',{}).get(key)
        if x is None or y is None:missing.append(key)
        elif x!=y:rejected.append('M06:'+key)
    if request.get('tax_basis') is None or candidate.get('tax_basis') is None:missing.append('tax_basis')
    elif request['tax_basis']!=candidate['tax_basis']:missing.append('approved_tax_basis_conversion')
    if request.get('intent')=='framework_draft':
        if not request.get('agreement_version_id') or not candidate.get('agreement_version_id'):missing.append('agreement_version_id')
        elif request['agreement_version_id']!=candidate['agreement_version_id']:rejected.append('M07:agreement_version_id')
        work_date=None
        if not request.get('work_date'):missing.append('actual_work_date')
        else:
            try:work_date=date.fromisoformat(request['work_date'])
            except (ValueError,TypeError):rejected.append('M07:invalid_work_date')
        if candidate.get('agreement_applicability_confirmed') is not True:missing.append('agreement_applicability')
        elif work_date is not None:
            try:
                start=date.fromisoformat(candidate['validity_from']);end=date.fromisoformat(candidate['validity_to'])
                if end<start:rejected.append('M07:invalid_validity_period')
                elif not start<=work_date<=end:rejected.append('M07:outside_approved_validity_period')
            except (KeyError,ValueError,TypeError):missing.append('approved_validity_period')
    for issue in candidate.get('blocking_issues',[]):missing.append('issue:'+issue)
    status='reject' if rejected else ('needs_information' if missing else 'compatible_candidate')
    return {'compatibility':status,'reject_reasons':rejected,'missing_conditions':sorted(set(missing)),
            'price_readiness':'source_pending_review','price_output':None,'settlement_total':None,
            'purpose':'executable draft specification only; no publication or calculation authority'}

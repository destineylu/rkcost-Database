"""Read-only A2 settlement preview and indicator candidate projection."""
from copy import deepcopy
from decimal import Decimal
import hashlib
import json

from .work_order_packets_hypothesis import canonical_snapshot_sha256
from .work_orders_hypothesis import WorkOrderBlocked

FORBIDDEN = {
    'payable_amount', 'approved_amount', 'confirmed_amount',
    'recommended_payment', 'payment_due', 'settlement_amount',
}


def _decimal_string(value):
    if isinstance(value, Decimal):
        return format(value, 'f')
    return value


def _canonical_value(value):
    if isinstance(value, Decimal):
        return format(value, 'f')
    if isinstance(value, dict):
        return {key: _canonical_value(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_canonical_value(child) for child in value]
    if isinstance(value, tuple):
        return [_canonical_value(child) for child in value]
    return value


def canonical_preview_sha256(value):
    canonical = _canonical_value(value)
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _invalid(packet, *, fingerprint=False):
    code = 'BLOCK_WORK_ORDER_PACKET_FINGERPRINT_MISMATCH' if fingerprint else 'BLOCK_WORK_ORDER_PACKET_INVALID'
    raise WorkOrderBlocked(code)


def _validate_packet(packet):
    if type(packet) is not dict:
        _invalid(packet)
    expected = {
        'status': 'HYPOTHESIS_ONLY', 'readiness': 'HYPOTHESIS_READY',
        'business_approved': False, 'payment_executable': False,
        'watermark': 'DO_NOT_USE_FOR_PAYMENT',
    }
    if any(packet.get(key) != value or type(packet.get(key)) is not type(value)
           for key, value in expected.items()):
        _invalid(packet)
    snapshot = packet.get('snapshot')
    digest = packet.get('snapshot_sha256')
    if type(snapshot) is not dict or type(digest) is not str:
        _invalid(packet)
    try:
        actual = canonical_snapshot_sha256(snapshot)
    except (TypeError, ValueError, RecursionError):
        _invalid(packet)
    if actual != digest:
        _invalid(packet, fingerprint=True)
    for key in ('work_order_key', 'revision', 'calculation_group_id', 'agreement_key'):
        if packet.get(key) != snapshot.get(key) or type(packet.get(key)) is not type(snapshot.get(key)):
            _invalid(packet)
    if type(packet.get('a0_result')) is not dict:
        _invalid(packet)
    a0 = packet['a0_result']
    if any(a0.get(key) != value or type(a0.get(key)) is not type(value)
           for key, value in expected.items() if key != 'readiness'):
        _invalid(packet)
    if type(a0.get('lines')) is not list or len(a0['lines']) != len(snapshot.get('lines', [])):
        _invalid(packet)
    if type(a0.get('hypothesis_result')) is not dict:
        _invalid(packet)
    return snapshot, a0, digest


def _assert_firewall(value):
    if isinstance(value, dict):
        if FORBIDDEN & set(value):
            raise WorkOrderBlocked('BLOCK_WORK_ORDER_PACKET_INVALID')
        if value.get('reference_eligible') is True or value.get('business_approved') is True:
            raise WorkOrderBlocked('BLOCK_WORK_ORDER_PACKET_INVALID')
        for child in value.values():
            _assert_firewall(child)
    elif isinstance(value, list):
        for child in value:
            _assert_firewall(child)


def build_settlement_preview_hypothesis(work_order_packet):
    """Project a validated A1 packet without recalculating or looking up prices."""
    snapshot, a0, packet_digest = _validate_packet(work_order_packet)
    raw_lines = snapshot['lines']
    if len(a0['lines']) != len(raw_lines):
        _invalid(work_order_packet)
    lines = []
    indicator_lines = []
    for raw, validated in zip(raw_lines, a0['lines']):
        required = ('position', 'price_code', 'quantity_raw', 'unit_raw', 'measurement_evidence_ref')
        if any(key not in raw for key in required) or any(key not in validated for key in ('unit_price_raw', 'line_amount')):
            _invalid(work_order_packet)
        if raw['position'] != validated.get('position') or raw['price_code'] != validated.get('price_code'):
            _invalid(work_order_packet)
        line = {key: deepcopy(raw[key]) for key in required}
        line.update({'unit_price_raw': deepcopy(validated['unit_price_raw']),
                     'line_amount': deepcopy(validated['line_amount'])})
        lines.append(line)
        indicator_lines.append({
            'position': deepcopy(raw['position']), 'price_code': deepcopy(raw['price_code']),
            'quantity_literal': deepcopy(raw['quantity_raw']), 'unit_literal': deepcopy(raw['unit_raw']),
            'unit_price_literal': deepcopy(validated['unit_price_raw']),
            'line_amount_hypothesis': deepcopy(validated['line_amount']),
            'measurement_evidence_ref': deepcopy(raw['measurement_evidence_ref']),
        })
    aggregate = deepcopy(a0['hypothesis_result'])
    preview = {
        'work_order_key': deepcopy(snapshot['work_order_key']), 'revision': snapshot['revision'],
        'calculation_group_id': deepcopy(snapshot['calculation_group_id']),
        'agreement_key': deepcopy(snapshot['agreement_key']), 'work_date': deepcopy(snapshot['work_date']),
        'line_count': len(lines), 'lines': lines, 'hypothesis_calculation': aggregate,
        'source_packet_sha256': packet_digest, 'status': 'HYPOTHESIS_ONLY',
        'readiness': 'HYPOTHESIS_SETTLEMENT_PREVIEW', 'watermark': 'DO_NOT_USE_FOR_PAYMENT',
        'hypothesis_only': True,
    }
    semantic_fields = {
        'project_type': None, 'location': None, 'process_notes': None,
        'applicability_conditions': None,
    }
    candidate = {
        'indicator_candidate_id': 'wic-' + packet_digest,
        'work_order_key': deepcopy(snapshot['work_order_key']),
        'work_order_revision': snapshot['revision'],
        'agreement_key': deepcopy(snapshot['agreement_key']),
        'calculation_group_id': deepcopy(snapshot['calculation_group_id']),
        'work_date': deepcopy(snapshot['work_date']), 'source_packet_sha256': packet_digest,
        'rule_provenance': deepcopy(work_order_packet.get('provenance', {})),
        'price_fact_provenance': deepcopy(work_order_packet.get('provenance', {}).get('price-facts.json')),
        'indicator_line_candidates': indicator_lines, 'semantic_fields': semantic_fields,
        'indicator_readiness': 'NOT_REFERENCE_READY',
        'indicator_blockers': [
            'PROJECT_TYPE_MISSING', 'LOCATION_MISSING', 'PROCESS_NOTES_MISSING',
            'APPLICABILITY_CONDITIONS_MISSING', 'RULE_NOT_BUSINESS_APPROVED',
            'PRICE_NOT_BUSINESS_APPROVED', 'HUMAN_REVIEW_REQUIRED',
        ], 'status': 'INDICATOR_CANDIDATE_ONLY', 'reference_eligible': False,
        'business_approved': False, 'human_confirmed': False,
        'watermark': 'DO_NOT_USE_FOR_REFERENCE_OR_PAYMENT',
    }
    preview['preview_snapshot'] = _canonical_value(preview)
    preview['preview_sha256'] = canonical_preview_sha256(preview['preview_snapshot'])
    candidate['candidate_snapshot'] = _canonical_value(candidate)
    candidate['candidate_sha256'] = canonical_preview_sha256(candidate['candidate_snapshot'])
    result = {'settlement_preview': preview, 'cost_indicator_candidate': candidate}
    _assert_firewall(result)
    return result


__all__ = ['build_settlement_preview_hypothesis', 'canonical_preview_sha256']

"""Read-only, hypothesis-only work-order validation and aggregation."""
import json
import math
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .rules.framework_086_hypothesis import HypothesisBlocked, calculate_hypothesis

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / 'data' / 'gold' / 'framework-086' / 'development-work-order-hypothesis-v1.json'
PRICE_PATH = ROOT / 'data' / 'gold' / 'framework-086' / 'price-facts.json'
DECIMAL_RE = re.compile(r'^-?(?:0|[1-9]\d*)(?:\.\d+)?$')
OBSCURED = {'3.84', '3.85', '3.86', '3.87', '3.115', '3.145'}


class WorkOrderBlocked(RuntimeError):
    def __init__(self, code, *, position=None, detail=None):
        self.code, self.position, self.detail = code, position, detail
        super().__init__(code)


def _config():
    return json.loads(CONFIG_PATH.read_text(encoding='utf-8'))


def _price_facts():
    data = json.loads(PRICE_PATH.read_text(encoding='utf-8'))
    return {str(row.get('code')): row for row in data if isinstance(row, dict)}


def _decimal(value, position):
    if value is None:
        raise WorkOrderBlocked('BLOCK_QUANTITY_REQUIRED', position=position)
    if isinstance(value, bool) or not isinstance(value, str) or not DECIMAL_RE.fullmatch(value):
        raise WorkOrderBlocked('BLOCK_INVALID_QUANTITY', position=position)
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise WorkOrderBlocked('BLOCK_INVALID_QUANTITY', position=position) from exc


def _evidence(value, position):
    if not isinstance(value, dict) or not value or any(not isinstance(k, str) or not isinstance(v, str) or not v.strip()
                                                       for k, v in value.items()):
        raise WorkOrderBlocked('BLOCK_MEASUREMENT_EVIDENCE_REQUIRED', position=position)


def calculate_work_order_hypothesis(calculation_group_id, agreement_key, work_date, lines,
                                    daywork_hours=None, overtime=False):
    config = _config()
    if not isinstance(calculation_group_id, str) or not calculation_group_id.strip():
        raise WorkOrderBlocked('BLOCK_CALCULATION_GROUP_REQUIRED')
    if agreement_key != config['agreement_key']:
        raise WorkOrderBlocked('BLOCK_AGREEMENT_KEY_MISMATCH')
    if not isinstance(work_date, str):
        raise WorkOrderBlocked('BLOCK_INVALID_WORK_DATE')
    try:
        current = date.fromisoformat(work_date)
    except ValueError as exc:
        raise WorkOrderBlocked('BLOCK_INVALID_WORK_DATE') from exc
    if current.isoformat() != work_date:
        raise WorkOrderBlocked('BLOCK_INVALID_WORK_DATE')
    if not isinstance(lines, list) or not lines:
        raise WorkOrderBlocked('BLOCK_LINES_REQUIRED')
    facts, seen = _price_facts(), set()
    validated, amounts = [], []
    for line in lines:
        if not isinstance(line, dict):
            raise WorkOrderBlocked('BLOCK_INVALID_LINE')
        if 'position' not in line:
            raise WorkOrderBlocked('BLOCK_POSITION_REQUIRED')
        position = line['position']
        if not isinstance(position, int) or isinstance(position, bool):
            raise WorkOrderBlocked('BLOCK_INVALID_POSITION', position=position)
        if position in seen:
            raise WorkOrderBlocked('BLOCK_DUPLICATE_POSITION', position=position)
        seen.add(position)
        if 'price_code' not in line or line['price_code'] is None or line['price_code'] == '':
            raise WorkOrderBlocked('BLOCK_PRICE_CODE_REQUIRED', position=position)
        code = line['price_code']
        if not isinstance(code, str):
            raise WorkOrderBlocked('BLOCK_INVALID_PRICE_CODE', position=position)
        if code == '3.100':
            raise WorkOrderBlocked('BLOCK_PRICE_CODE_NOT_PRESENT', position=position)
        if code in OBSCURED:
            raise WorkOrderBlocked('BLOCK_OBSCURED_PRICE', position=position)
        fact = facts.get(code)
        if fact is None or not fact.get('unit_price_raw'):
            raise WorkOrderBlocked('BLOCK_PRICE_CODE_NOT_FOUND', position=position)
        quantity = _decimal(line.get('quantity_raw'), position)
        if quantity < 0:
            raise WorkOrderBlocked('BLOCK_NEGATIVE_QUANTITY', position=position)
        if quantity == 0 and not str(line.get('zero_reason', '')).strip():
            raise WorkOrderBlocked('BLOCK_ZERO_QUANTITY_REASON_REQUIRED', position=position)
        unit = line.get('unit_raw')
        if not isinstance(unit, str) or not unit:
            raise WorkOrderBlocked('BLOCK_UNIT_REQUIRED', position=position)
        if unit != fact.get('unit_raw'):
            raise WorkOrderBlocked('BLOCK_UNIT_MISMATCH', position=position)
        _evidence(line.get('measurement_evidence_ref'), position)
        price = Decimal(str(fact['unit_price_raw']))
        amount = quantity * price
        amounts.append(amount)
        validated.append({**line, 'quantity_decimal': quantity, 'unit_price_raw': str(fact['unit_price_raw']),
                          'line_amount': amount})
    try:
        aggregate = calculate_hypothesis(str(sum(amounts, Decimal('0'))), daywork_hours=daywork_hours,
                                          overtime=overtime, on_date=work_date)
    except HypothesisBlocked as exc:
        raise WorkOrderBlocked(exc.code) from exc
    forbidden = {'approved_amount', 'payable_amount', 'settlement_amount', 'confirmed_amount', 'recommended_payment'}
    return {**{key: config[key] for key in ('scenario_id', 'status', 'business_approved', 'payment_executable', 'watermark')},
            'calculation_group_id': calculation_group_id, 'agreement_key': agreement_key,
            'work_date': str(work_date), 'lines': validated, 'S': sum(amounts, Decimal('0')),
            'hypothesis_result': aggregate, 'block_diagnostics': [],
            'automatic_merge': config['automatic_merge'], 'automatic_split': config['automatic_split'],
            'forbidden_fields': sorted(forbidden)}

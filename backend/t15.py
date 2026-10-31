"""T15 read-only historical price reference over T13 matches."""
from decimal import Decimal, InvalidOperation

from backend.t13 import match, POTENTIAL_MATCH, NEEDS_MORE_INFO, NOT_COMPARABLE
from backend.t12 import confirmed_request_snapshot
from backend.t13 import UNIT_ALIASES
from backend.core.validation import canonical_digest

REFERENCE_ELIGIBLE = 'REFERENCE_ELIGIBLE'
REFERENCE_CONDITIONAL = 'REFERENCE_CONDITIONAL'
REFERENCE_INSUFFICIENT = 'REFERENCE_INSUFFICIENT'
ELIGIBILITY_REACHABILITY = {
    'REFERENCE_ELIGIBLE': False,
    'REFERENCE_CONDITIONAL': False,
    'PRICE_RANGE': False,
}
PRICE_RANGE_STATUS = 'DISABLED_BY_EVIDENCE_LIMITATION'

_REQUIRED_CONTEXT = {
    'tax_basis': '税费口径', 'business_date': '价格日期',
    'supply_mode': '供应方式', 'measurement_basis': '工程条件',
}


def _value(row, key):
    return next((item.get('value') for item in row.get('context', [])
                 if item.get('key') == key and item.get('state') == 'confirmed'), None)


def _known(value):
    return value is not None and str(value).strip().casefold() not in {'', 'unknown', '未知', 'not_confirmed'}


def _price(row):
    raw = row.get('unit_price', row.get('fields', {}).get('unit_price_raw'))
    try:
        value = Decimal(str(raw)) if _known(raw) else None
        return value if value is not None and value.is_finite() and value >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def _reference_row(item, candidate):
    unknown = list(candidate.get('unknown_conditions', []))
    differences = list(candidate.get('different_conditions', []))
    same = list(candidate.get('same_conditions', []))
    # T12/T13 currently expose no independent bilateral confirmations for
    # material, workmanship, or the requested price context. Preserve the
    # existing candidate UNKNOWN markers; never infer these from free text.
    for key, label in _REQUIRED_CONTEXT.items():
        if not _known(_value(candidate, key)):
            unknown.append(label)
    if not _known(candidate.get('unit_price')):
        unknown.append('历史原始单价')
    price = _price(candidate)
    if price is None:
        unknown.append('有效历史单价')
    if not _known(candidate.get('stage')) or candidate.get('field_states', {}).get('stage') != 'confirmed':
        unknown.append('历史价格阶段')
    if UNIT_ALIASES.get(str(candidate.get('unit')).strip().casefold()) is None or candidate.get('field_states', {}).get('unit_raw') != 'confirmed':
        unknown.append('计量单位')
    hard_conflicts = {'计量单位', '规格/技术参数'} & set(differences)
    if candidate.get('comparability') == NOT_COMPARABLE or hard_conflicts:
        level = NOT_COMPARABLE
        explanation = '存在明确条件冲突，不能作为价格参考。'
    elif candidate.get('comparability') == NEEDS_MORE_INFO or unknown:
        level = REFERENCE_INSUFFICIENT
        explanation = '缺少必要条件；UNKNOWN 不视为一致，暂不能形成参考价格。'
    elif differences:
        level = REFERENCE_INSUFFICIENT
        explanation = '存在差异且当前快照缺少双边确认，暂不能形成价格参考。'
    elif candidate.get('comparability') == POTENTIAL_MATCH and price is not None:
        level = REFERENCE_INSUFFICIENT
        explanation = '当前 T12/T13 未提供材料、工艺及需求侧价格条件的双边确认。'
    else:
        level = REFERENCE_INSUFFICIENT
        explanation = '历史单价或关键确认条件不足。'
    return {
        'work_item': item.get('description'), 'candidate_id': candidate.get('candidate_id'),
        'name': candidate.get('name'), 'specification': candidate.get('specification'),
        'quantity': item.get('quantity'), 'historical_price': candidate.get('unit_price'),
        'supply_mode': _value(candidate, 'supply_mode'),
        'measurement_basis': _value(candidate, 'measurement_basis'),
        'historical_unit': candidate.get('unit'), 'stage': candidate.get('stage'),
        'stage_label': candidate.get('stage_label'), 'business_date': _value(candidate, 'business_date'),
        'tax_basis': _value(candidate, 'tax_basis'), 'same_conditions': list(dict.fromkeys(same)),
        'different_conditions': list(dict.fromkeys(differences)),
        'unknown_conditions': list(dict.fromkeys(unknown)), 'level': level,
        'explanation': explanation, 'source_file': candidate.get('source_file'),
        'source_sha256': candidate.get('source_sha256'), 'row_evidence_id': candidate.get('row_evidence_id'),
        'contract_evidence_id': candidate.get('contract_evidence_id'),
        'confirmed_by': candidate.get('confirmed_by'), 'status': candidate.get('status'),
        '_price_decimal': price,
    }


def reference(actor, request_id, revision=None, *, limit=20):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('T15 每个工作项最多处理20个候选。')
    snapshot = confirmed_request_snapshot(actor, request_id, revision=revision)
    if len(snapshot['work_items']) > 20:
        raise ValueError('T15 一次最多处理20个工作项，请拆分需求；未执行部分匹配。')
    result = match(actor, request_id, revision=revision, limit=limit)
    if result['snapshot_sha256'] != canonical_digest(snapshot):
        raise ValueError('需求已变化，请重新查询。')
    result['price_reference_mode'] = True
    result['eligibility_reachability'] = dict(ELIGIBILITY_REACHABILITY)
    result['price_range_status'] = PRICE_RANGE_STATUS
    result['candidate_limit'] = limit
    for item in result['work_items']:
        item['quantity'] = snapshot['work_items'][item['index']].get('quantity')
        references = [_reference_row(item, candidate) for candidate in item.get('candidates', [])
                      if candidate.get('status') == 'HUMAN_CONFIRMED']
        eligible = [row for row in references if row['level'] == REFERENCE_ELIGIBLE]
        prices = [row['_price_decimal'] for row in eligible if row['_price_decimal'] is not None]
        stages = {row['stage'] for row in eligible}
        taxes = {row['tax_basis'] for row in eligible}
        bases = {(UNIT_ALIASES.get(str(row['historical_unit']).strip().casefold()),
                  row['specification'], row['supply_mode'], row['measurement_basis'],
                  row['business_date']) for row in eligible}
        if (ELIGIBILITY_REACHABILITY['PRICE_RANGE'] and len(prices) > 1
                and len(stages) == 1 and len(taxes) == 1 and len(bases) == 1):
            item['price_range'] = {'min': min(eligible, key=lambda r: r['_price_decimal'])['historical_price'],
                                   'max': max(eligible, key=lambda r: r['_price_decimal'])['historical_price'], 'count': len(prices)}
        else:
            item['price_range'] = None
        item['eligibility_reachability'] = dict(ELIGIBILITY_REACHABILITY)
        item['price_range_status'] = PRICE_RANGE_STATUS
        for row in references:
            row.pop('_price_decimal', None)
        item['price_references'] = references
        item['reference_message'] = ('当前 T12/T13 证据结构不支持完整双边价格参考资格，'
                                     'REFERENCE_ELIGIBLE/REFERENCE_CONDITIONAL 不可达；'
                                     '价格区间已因证据限制禁用。'
                                     if not item['price_range'] else '价格区间直接来自同阶段、同税费口径的已确认历史单价。')
    return result

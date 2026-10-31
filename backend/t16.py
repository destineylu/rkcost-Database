"""T16 read-only evidence-gap and comparability matrix over T15 results."""
from backend.t12 import confirmed_request_snapshot
from backend.t15 import reference
from backend.t13 import UNIT_ALIASES

MATCHED = 'MATCHED'
DIFFERENT = 'DIFFERENT'
REQUEST_UNKNOWN = 'REQUEST_UNKNOWN'
HISTORY_UNKNOWN = 'HISTORY_UNKNOWN'
BOTH_UNKNOWN = 'BOTH_UNKNOWN'
NOT_COMPARABLE = 'NOT_COMPARABLE'
INSUFFICIENT_EVIDENCE = 'INSUFFICIENT_EVIDENCE'

_CONDITIONS = (
    ('工作内容', 'description', 'name'),
    ('工程量单位', 'unit', 'unit_raw'),
    ('规格', 'specification', 'specification'),
    ('材料或设备', 'material_or_equipment_observation', 'material_or_equipment_observation'),
    ('施工工艺', 'process_or_workmanship_observation', 'process_or_workmanship_observation'),
    ('供应方式', 'supply_mode', 'supply_mode'),
    ('工程条件', 'measurement_basis', 'measurement_basis'),
    ('价格阶段', None, 'stage'),
    ('税费口径', None, 'tax_basis'),
    ('价格日期', None, 'business_date'),
)

_REQUEST_FIELDS = {
    '工作内容': 'description', '工程量单位': 'unit', '规格': 'specification',
    '材料或设备': 'material_or_equipment_observation', '施工工艺': 'process_or_workmanship_observation',
    '供应方式': 'supply_mode',
}
_NOT_REPRESENTABLE = {'工程条件', '价格阶段', '税费口径', '价格日期'}

def _known(value):
    return value is not None and str(value).strip().casefold() not in {'', 'unknown', '未知', 'not_confirmed'}

def _history_value(candidate, key):
    if key in {'stage'}:
        return candidate.get(key), candidate.get('field_states', {}).get(key) == 'confirmed'
    if key in {'tax_basis', 'supply_mode', 'measurement_basis', 'business_date'}:
        entry = next((x for x in candidate.get('context', []) if x.get('key') == key), None)
        return (entry or {}).get('value'), bool(entry and entry.get('state') == 'confirmed')
    value = candidate.get('fields', {}).get(key, candidate.get(key))
    confirmed = candidate.get('field_states', {}).get(key) == 'confirmed'
    return value, confirmed

def _state(request_value, history_value, history_confirmed=True, *, unit=False):
    request_known = _known(request_value)
    history_known = _known(history_value) and history_confirmed
    if request_known and history_known:
        if unit:
            request_value = UNIT_ALIASES.get(str(request_value).strip().casefold())
            history_value = UNIT_ALIASES.get(str(history_value).strip().casefold())
            if request_value is None or history_value is None:
                return REQUEST_UNKNOWN if request_value is None else HISTORY_UNKNOWN
        return MATCHED if str(request_value).strip().casefold() == str(history_value).strip().casefold() else NOT_COMPARABLE if unit else DIFFERENT
    if not request_known and not history_known:
        return BOTH_UNKNOWN
    if not request_known:
        return REQUEST_UNKNOWN
    return HISTORY_UNKNOWN

def _matrix(item, candidate):
    rows = []
    gaps = []
    for label, request_key, history_key in _CONDITIONS:
        request_value = item.get(request_key) if request_key else None
        history_value, history_confirmed = _history_value(candidate, history_key)
        history_known = _known(history_value) and history_confirmed
        state = _state(request_value, history_value, history_confirmed, unit=label == '工程量单位')
        if state in {REQUEST_UNKNOWN, HISTORY_UNKNOWN, BOTH_UNKNOWN}:
            missing = '需求侧未确认' if state == REQUEST_UNKNOWN else ('历史侧未确认' if state == HISTORY_UNKNOWN else '双方均未确认')
            gaps.append({'condition': label, 'comparison': state, 'reason': missing, 'action': f'人工确认{label}后再比较'})
        elif state in {DIFFERENT, NOT_COMPARABLE}:
            gaps.append({'condition': label, 'comparison': state, 'reason': '双方已确认但值不同', 'action': f'人工判断{label}差异是否可接受'})
        rows.append({'condition': label, 'request_value': request_value, 'history_value': history_value,
                     'request_confirmation': 'confirmed' if _known(request_value) else 'unknown',
                     'history_confirmation': 'confirmed' if history_known else 'unknown',
                     'comparison': state,
                     'missing_reason': gaps[-1]['reason'] if gaps and gaps[-1]['condition'] == label else None,
                     'human_confirmation': gaps[-1]['action'] if gaps and gaps[-1]['condition'] == label else None})
    return rows, gaps

def compare(actor, request_id, revision=None, *, limit=20):
    """Return a per-work-item condition matrix using the confirmed T12 boundary."""
    snapshot = confirmed_request_snapshot(actor, request_id, revision=revision)
    result = reference(actor, request_id, revision=revision, limit=limit)
    result['comparability_mode'] = True
    result['evidence_status'] = INSUFFICIENT_EVIDENCE
    for item_result in result['work_items']:
        source_item = snapshot['work_items'][item_result['index']]
        matrices, gaps = [], []
        for candidate in item_result.get('candidates', []):
            candidate_id = candidate.get('candidate_id')
            matrix, candidate_gaps = _matrix(source_item, candidate)
            matrices.append({'candidate_id': candidate_id, 'name': candidate.get('name'),
                             'comparability': candidate.get('comparability'), 'conditions': matrix,
                             'confirmation_gaps': candidate_gaps})
            gaps.extend(candidate_gaps)
        item_result['condition_matrices'] = matrices
        item_result['confirmation_gaps'] = gaps
        item_result['evidence_status'] = INSUFFICIENT_EVIDENCE
    gaps = []
    seen = set()
    for item_result in result['work_items']:
        for matrix in item_result.get('condition_matrices', []):
            for gap in matrix.get('confirmation_gaps', []):
                condition = gap['condition']
                comparison = gap.get('comparison')
                if condition in _REQUEST_FIELDS and comparison in {REQUEST_UNKNOWN, BOTH_UNKNOWN}:
                    category = 'REQUEST_EDITABLE'
                    request_field = _REQUEST_FIELDS[condition]
                elif condition in _NOT_REPRESENTABLE:
                    category, request_field = 'NOT_REPRESENTABLE_IN_T12', None
                elif comparison in {DIFFERENT, NOT_COMPARABLE}:
                    category, request_field = 'HUMAN_DIFFERENCE_REVIEW', None
                else:
                    category, request_field = 'HISTORY_ONLY', None
                key = (item_result['index'], request_field or condition)
                if key in seen:
                    continue
                seen.add(key)
                gaps.append({'work_item_index': item_result['index'], 'condition': condition,
                             'request_field': request_field, 'category': category,
                             'comparison': comparison, 'reason': gap['reason'], 'message': (
                                 '历史资料缺失，需要核对历史来源；不会写入当前需求。' if category == 'HISTORY_ONLY'
                                 else '双方已有确认事实但存在差异，需要人工判断。' if category == 'HUMAN_DIFFERENCE_REVIEW'
                                 else '当前需求模型尚不能记录该条件，本阶段不自动补充。' if category == 'NOT_REPRESENTABLE_IN_T12'
                                 else '当前需求未确认，请在 T12 草稿中手动补充。')})
    result['handoff_gaps'] = gaps
    result['request_editable_gap'] = any(g['category'] == 'REQUEST_EDITABLE' for g in gaps)
    return result

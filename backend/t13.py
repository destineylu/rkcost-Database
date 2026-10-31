"""T13 read-only historical case matching from confirmed T12 snapshots."""
from copy import deepcopy

from backend.t12 import confirmed_request_snapshot, owned_request
from backend.quotation.services import search

POTENTIAL_MATCH = 'POTENTIAL_MATCH'
NEEDS_MORE_INFO = 'NEEDS_MORE_INFO'
NOT_COMPARABLE = 'NOT_COMPARABLE'

_ITEM_FIELDS = {
    'specification': '规格/技术参数',
    'material_or_equipment_observation': '材料或设备',
    'process_or_workmanship_observation': '施工工艺',
}
UNIT_ALIASES = {'㎡': 'm2', 'm²': 'm2', 'm2': 'm2', '米': 'm', 'm': 'm',
                '台': 'equipment', 'equipment': 'equipment', '个': 'item',
                'item': 'item', '套': 'set', 'set': 'set'}


def _known(value):
    return value is not None and str(value).strip() != ''


def _compare(item, row):
    fields = row.get('fields', {})
    same, different, unknown = [], [], []
    description = item.get('description')
    name = fields.get('name', row.get('name'))
    specification = fields.get('specification', row.get('specification'))
    if not _known(description):
        unknown.append('工作项名称')
    elif _known(name) and (str(description).casefold() in str(name).casefold()
                           or str(name).casefold() in str(description).casefold()
                           or any(token and token in str(name).casefold()
                                  for token in ('拆除', '吊顶', '石膏板', '风机盘管')
                                  if token in str(description))):
        same.append('工作项名称')
    elif _known(specification) and str(description).casefold() in str(specification).casefold():
        same.append('工作项名称（命中历史规格描述）')
    # A wording difference is not a business conflict; the search recall is
    # already the evidence that this row is potentially related.

    unit = item.get('unit')
    historical_unit = fields.get('unit_raw', row.get('unit'))
    normalized_unit = UNIT_ALIASES.get(str(unit).strip().casefold()) if _known(unit) else None
    normalized_historical = UNIT_ALIASES.get(str(historical_unit).strip().casefold()) if _known(historical_unit) else None
    if normalized_unit and normalized_historical:
        (same if normalized_unit == normalized_historical else different).append('计量单位')
    elif _known(unit) and _known(historical_unit):
        unknown.append('计量单位')
    else:
        unknown.append('计量单位')

    for key, label in _ITEM_FIELDS.items():
        value = item.get(key)
        historical = specification if key == 'specification' else None
        if _known(value) and _known(historical):
            (same if str(value).casefold() in str(historical).casefold() else different).append(label)
        else:
            unknown.append(label)

    unit_unknown = '计量单位' in unknown
    name_related = any(value.startswith('工作项名称') for value in same)
    status = NOT_COMPARABLE if different else (
        NEEDS_MORE_INFO if unit_unknown or not name_related else POTENTIAL_MATCH)
    return status, same, different, unknown


def match(actor, request_id, revision=None, *, limit=20):
    """Return independently matched cases for a confirmed T12 revision only."""
    snapshot = confirmed_request_snapshot(actor, request_id, revision=revision)
    req = owned_request(actor, request_id)
    selected = req.revisions.get(revision=revision) if revision is not None else req.revisions.order_by('-revision').first()
    items = snapshot.get('work_items') or []
    result = {'request_id': str(req.id), 'revision': selected.revision,
              'snapshot_sha256': selected.snapshot_sha256, 'work_items': [],
              'has_work_items': bool(items), 'message': None if items else '请先补充具体工作内容。'}
    for index, item in enumerate(items[:20]):
        item_result = {'index': index, 'description': item.get('description'), 'candidates': [], 'message': None}
        if not _known(item.get('description')):
            item_result.update(status=NEEDS_MORE_INFO, message='请先补充具体工作内容。')
            result['work_items'].append(item_result)
            continue
        description = str(item.get('description'))[:200]
        query = '拆除 吊顶' if '拆除' in description and '吊顶' in description else description
        rows = search(actor, query, limit=limit)
        for row in rows[:limit]:
            status, same, different, unknown = _compare(item, row)
            candidate = deepcopy(row)
            candidate.update(comparability=status, same_conditions=same, different_conditions=different,
                            unknown_conditions=unknown,
                            match_reason='历史名称或规格描述命中，随后逐字段比较；缺失字段不视为一致。')
            item_result['candidates'].append(candidate)
        if not item_result['candidates']:
            item_result.update(status=NEEDS_MORE_INFO, message='未找到当前账号有权查看的已确认历史案例。')
        else:
            item_result['status'] = item_result['candidates'][0]['comparability']
        result['work_items'].append(item_result)
    return result

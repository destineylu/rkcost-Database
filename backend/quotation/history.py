"""Plain-language before/after description of a quote edit, built from the audit snapshots."""
from .models import DISCIPLINES

DISCIPLINE_LABELS = dict(DISCIPLINES)
TAX_BASIS = {'unset': '未设置', 'included': '已含税，不另计', 'add': '另计税费'}
SOURCE_LABELS = {'MANUAL_BOQ': '导入清单（未定价）', 'MANUAL_REFERENCE': '人工参考，未批准', 'MANUAL': '本次手工录入', 'MANUAL_DRAFT': '本次手工录入'}


def _line_label(line):
    return (line.get('reference_snapshot') or {}).get('name') or '未命名子目'


def _price(line):
    value = (line.get('reference_snapshot') or {}).get('unit_price')
    return '未填' if value in (None, '') else str(value)


def _qty(line):
    return '未填' if line.get('quantity') in (None, '') else str(line['quantity'])


def _source(line):
    return SOURCE_LABELS.get((line.get('reference_snapshot') or {}).get('source_type'), '历史价格')


def removed_lines(before, after, current_ids):
    """Lines a removal took out, and whether each can still be put back."""
    kept = {line['id'] for line in (after or {}).get('lines', [])}
    return [{'id': line['id'], 'name': _line_label(line), 'quantity': _qty(line), 'restorable': line['id'] not in current_ids}
            for line in (before or {}).get('lines', []) if line['id'] not in kept]


def describe(before, after):
    """List of readable change sentences; empty when nothing business-visible changed."""
    if not after:
        return []
    before = before or {}
    notes = []
    old = {line['id']: line for line in before.get('lines', [])}
    new = {line['id']: line for line in after.get('lines', [])}
    for field, label in (('name', '报价名称'), ('building', '楼栋'), ('floor', '楼层'), ('notes', '报价说明')):
        if (before.get(field) or '') != (after.get(field) or '') and before:
            notes.append(f'{label}：{before.get(field) or "空"} → {after.get(field) or "空"}')
    added = [line for key, line in new.items() if key not in old]
    if added and old:
        notes.append(f'新增 {len(added)} 行：' + '、'.join(_line_label(line) for line in added[:5]) + ('…' if len(added) > 5 else ''))
    elif added:
        notes.append(f'导入或新增 {len(added)} 行子目')
    for key, line in old.items():
        if key not in new:
            notes.append(f'删除子目：{_line_label(line)}')
            continue
        now = new[key]
        name = _line_label(now)
        if _qty(line) != _qty(now):
            notes.append(f'{name}：工程量 {_qty(line)} → {_qty(now)}')
        if _price(line) != _price(now):
            notes.append(f'{name}：单价 {_price(line)} → {_price(now)}（{_source(now)}）')
        elif _source(line) != _source(now):
            notes.append(f'{name}：价格来源 {_source(line)} → {_source(now)}')
        if line.get('discipline') != now.get('discipline'):
            notes.append(f'{name}：专业 {DISCIPLINE_LABELS.get(line.get("discipline"), "其他")} → {DISCIPLINE_LABELS.get(now.get("discipline"), "其他")}')
    po_old, po_new = before.get('pricing_options') or {}, after.get('pricing_options') or {}
    if po_old != po_new:
        measures_old, measures_new = po_old.get('measures_amount'), po_new.get('measures_amount')
        notes.append(f'费用参数：措施费 {measures_old if measures_old not in (None, "") else "未设置"} → {measures_new if measures_new not in (None, "") else "未设置"}；'
                     f'税费口径 {TAX_BASIS.get(po_old.get("tax_basis", "unset"), "未设置")} → {TAX_BASIS.get(po_new.get("tax_basis", "unset"), "未设置")}'
                     + (f'；税率 {po_new.get("tax_rate")}%' if po_new.get('tax_rate') not in (None, '') else ''))
    return notes

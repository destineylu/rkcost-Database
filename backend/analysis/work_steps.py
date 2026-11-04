"""Explicit rules that split a requirement into work steps and judge case relevance.

A requirement such as "拆除原吊顶、重新安装石膏板吊顶，并完成乳胶漆修复" is three
priced steps. Cases are retrieved per step so no step is crowded out, duplicate records of
one priced item are folded together, and cases whose location or scope differs are flagged.
These are wording rules, not a language model; they never create or change a price.
"""
import re

# Object vocabulary: label -> words that identify it in requirement or price text.
OBJECTS = {
    '吊顶': ('吊顶', '天花', '顶棚'), '石膏板': ('石膏板',), '矿棉板': ('矿棉板',), '铝扣板': ('铝扣板',),
    '乳胶漆': ('乳胶漆', '涂料', '油漆', '面漆'), '墙面': ('墙面', '墙身'), '地面': ('地面', '地坪'),
    '地毯': ('地毯',), '地砖': ('地砖',), '墙砖': ('墙砖',), '隔墙': ('隔墙',), '门': ('门扇', '木门', '玻璃门'),
    '洁具': ('洁具', '坐便', '台盆'), '防水': ('防水',), '风机盘管': ('风机盘管',), '风管': ('风管',),
    '新风': ('新风',), '灯具': ('灯具', '灯盘', '筒灯'), '电气': ('电气', '电线', '配电'), '喷淋': ('喷淋',),
    '烟感': ('烟感',), '给排水': ('给排水', '水管'),
}
ACTIONS = [
    ('拆除', ('拆除', '拆旧', '铲除', '拆')),
    ('安装', ('重新安装', '安装', '新做', '新装', '重做', '铺贴', '制作', '更换')),
    ('修复', ('修复', '修补', '翻新', '涂刷', '刷')),
]
DEMOLITION = ACTIONS[0][1]
# Locations or scopes that change what a price covers.
SCENES = ('墙面', '柱面', '地面', '卫生间', '楼梯间', '中庭', '走廊', '机房', '外立面', '大堂', '电梯厅')
BROAD_SCOPE = (('毛坯', '范围更广：拆除至原始毛坯，包含的工作多于本次'),
               ('综合价', '综合单价：可能包含多项工作，需对照原清单组成'),
               ('包干', '包干价：不按单项工程量计价'))


CEILING_MATERIALS = ('石膏板', '矿棉板', '铝扣板')


def _objects(text):
    return [name for name, words in OBJECTS.items() if any(w in text for w in words)]


def _action(text):
    for label, words in ACTIONS:
        if any(w in text for w in words):
            return label
    return ''


def split_steps(requirement):
    """Return ordered work steps: {'label', 'action', 'objects'}; empty when nothing explicit."""
    clauses = [c for c in re.split(r'[，,。；;、]|并且|并|以及|及|和|然后', str(requirement or '')) if c.strip()]
    steps, seen = [], set()
    last_objects = []
    for clause in clauses:
        objects = _objects(clause)
        action = _action(clause)
        if not objects and action and last_objects:
            objects = last_objects  # "拆除并重新安装吊顶" style clauses share their object
        if not objects or not action:
            if objects:
                last_objects = objects
            continue
        last_objects = objects
        # Ceiling is the carrier, so it reads last: 安装石膏板吊顶, 乳胶漆修复, 拆除吊顶.
        phrase = ''.join([o for o in objects if o != '吊顶'] + (['吊顶'] if '吊顶' in objects else []))
        label = phrase + '修复' if action == '修复' else action + phrase
        key = (action, tuple(objects))
        if key in seen:
            continue
        seen.add(key)
        steps.append({'label': label, 'action': action, 'objects': objects})
    return steps


def matches_step(step, text):
    """A price line belongs to a step when it names every object and fits the action."""
    if not all(any(w in text for w in OBJECTS[o]) for o in step['objects']):
        return False
    demolition = any(w in text for w in DEMOLITION)
    return demolition if step['action'] == '拆除' else not demolition


def _first_position(step, text):
    """Where the step's distinguishing material first appears; the carrier ceiling only as fallback."""
    objects = [o for o in step['objects'] if o != '吊顶'] or step['objects']
    found = [text.find(w) for o in objects for w in OBJECTS[o] if w in text]
    return min(found) if found else len(text)


FINISHES = ('乳胶漆', '涂料', '腻子', '油漆', '面漆', '磨光漆')
# Words that show a paint line is about something else: other substrates, or removal only.
NOT_REPAINT = ('管道', '金属', '钢结构', '钢架', '外墙', '清除', '清理', '铲除', '防火')


def line_belongs(step, name):
    """Whether a priced item NAME is this step's work. Specification text and a bracketed
    "includes" note do not make a line about the thing they mention."""
    core = re.sub(r'[（(]含[^）)]*[）)]', '', str(name or ''))
    if not matches_step(step, core):
        return False
    if step['action'] == '安装' and '吊顶' in step['objects'] and any(word in core for word in FINISHES):
        return False
    return not (step['action'] == '修复' and any(word in core for word in NOT_REPAINT))


def assign_step(steps, text):
    """The one step a price line belongs to, or None. Ties go to the material named first."""
    candidates = [s for s in steps if matches_step(s, text)]
    if not candidates:
        return None
    return min(candidates, key=lambda s: _first_position(s, text))


def material_gap(step, text):
    """For a ceiling step naming a material: '' when the line names it, 'unspecified' when the
    line names no ceiling material, or the other material it names (a different product)."""
    wanted = [o for o in step['objects'] if o in CEILING_MATERIALS]
    if not wanted or '吊顶' not in step['objects']:
        return None
    named = [m for m in CEILING_MATERIALS if any(w in text for w in OBJECTS[m])]
    if any(m in named for m in wanted):
        return ''
    return named[0] if named else 'unspecified'


def lenient_step(steps, text):
    """A ceiling line with the right action but no material named still belongs to the step;
    the missing material is reported, never assumed. Returns (step, note) or (None, note)."""
    for step in steps:
        gap = material_gap(step, text)
        if gap is None or gap == '':
            continue
        relaxed = {**step, 'objects': [o for o in step['objects'] if o not in CEILING_MATERIALS]}
        if not matches_step(relaxed, text):
            continue
        wanted = '、'.join(o for o in step['objects'] if o in CEILING_MATERIALS)
        if gap == 'unspecified':
            return step, f'名称与规格未注明{wanted}，需核对吊顶材料后再比较'
        return None, f'材料不同（{gap}，本次为{wanted}），不能直接比价'
    return None, ''


def key_terms(requirement):
    """Words used for the keyword hit display: objects and actions named in the requirement."""
    terms = [o for o in OBJECTS if any(w in requirement for w in OBJECTS[o])]
    terms += [label for label, words in ACTIONS if any(w in requirement for w in words)]
    return terms


def hit_terms(terms, text):
    hits = []
    for term in terms:
        words = OBJECTS.get(term) or dict(ACTIONS).get(term) or (term,)
        if any(w in text for w in words):
            hits.append(term)
    return hits


AREA_UNITS = ('㎡', 'm2', 'm²', '平米', '平方米', '平方')
RESTORE_WORDS = ('恢复', '修复', '新做', '重做', '安装')


def area_requirement(requirement):
    match = re.search(r'(\d+(?:\.\d+)?)\s*(㎡|m2|m²|平方米|平米)', str(requirement or ''))
    return match.group(1) + '㎡' if match else ''


def is_area_unit(unit):
    unit = str(unit or '').strip().lower()
    return any(u in unit for u in AREA_UNITS)


def _quote(text, word, width=10):
    at = text.find(word)
    start = max(0, at - width)
    return ('…' if start else '') + text[start:at + len(word) + width].strip() + ('…' if at + len(word) + width < len(text) else '')


def scope_notes(requirement, row):
    """Differences that limit comparability. Each note cites the field and words it rests on;
    a difference without such evidence in the price line itself is not asserted."""
    item = str(row.get('item') or '')
    spec = str(row.get('spec') or '')
    notes = []
    for word, message in BROAD_SCOPE:
        if word in requirement:
            continue
        if word in item:
            notes.append(f'{message}（依据：名称“{_quote(item, word)}”）')
        elif word in spec:
            notes.append(f'{message}（依据：规格“{_quote(spec, word)}”）')
    # Only the priced item name defines the scope; reasons written in the spec do not.
    demolish = next((w for w in DEMOLITION if w in item), '')
    restore = next((w for w in RESTORE_WORDS if w in item), '')
    if demolish and restore:
        notes.append(f'拆除与恢复合计：一个价格含两道工序（依据：名称“{item[:24]}”）')
    for scene in SCENES:
        if scene in requirement or (scene == '墙面' and '墙' in requirement):
            continue
        if scene in item:
            notes.append(f'施工部位不同（{scene}）（依据：名称“{_quote(item, scene)}”）')
            break
        if scene in spec:
            notes.append(f'施工部位不同（{scene}）（依据：规格“{_quote(spec, scene)}”）')
            break
    return notes


def unit_note(requirement, row):
    """Lines not priced by area cannot be compared with a per-㎡ price; they are accessories."""
    if area_requirement(requirement) and not is_area_unit(row.get('unit_value')):
        return f'按“{str(row.get("unit_value") or "未载单位").strip()}”计价，不能与元/㎡直接比较'
    return ''


def fold_key(row):
    """Records of the same priced item in one project are one case, whatever the stage or row."""
    unit = str(row.get('unit_value') or '').strip().lower()
    unit = 'm2' if is_area_unit(unit) else unit
    rate = row.get('rate_decimal')
    rate = format(rate.normalize(), 'f') if rate is not None else ''
    return (str(row.get('item') or '').strip(), str(row.get('spec') or '').strip(), unit,
            rate, str(row.get('project') or '').strip())


PROJECT_FOLDER = re.compile(r'^\s*(\d{2,4}|RK-[A-Z]+-[A-Z]+-\d{4}-\d{3})\s+\S')


def project_folder(row):
    """The project a price line comes from: its numbered project folder (e.g. "022 英特尔装修恢复"),
    so bid, contract and settlement files of one project count once. Falls back to the file name."""
    parts = [p for p in re.split(r'[\\/]+', str(row.get('path') or '')) if p]
    for part in parts[:-1]:
        if PROJECT_FOLDER.match(part):
            return part.strip()
    return parts[-1].rsplit('.', 1)[0] if parts else str(row.get('project') or '')

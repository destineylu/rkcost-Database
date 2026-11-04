"""Comparison groups of historical prices, read from the words and columns of each line.

Seven conditions decide whether two prices can be compared: item name, workmanship,
specification, unit, supply scope, tax and contract stage. A condition the line does not state
is shown as pending, never inferred.
"""
import re
from .work_steps import is_area_unit

PENDING = '待确认'
# Words that change what a line of work is. Only words present in the line are recorded.
CRAFT_WORDS = ('单层', '双层', '防水', '防火', '矿棉板', '硅钙板', '铝扣板', '格栅', '石膏板', '轻钢龙骨', '保护性', '新做', '恢复', '修复',
               '含乳胶漆', '不含管线', '嵌入式', '吸顶', '可调角度', '定制', '甲指')
STAGE_CLASSES = {'合同': '合同结算类', '结算': '合同结算类', '审核价': '合同结算类', '投标': '报价类', '报价': '报价类', '物料报价': '报价类', '测算': '测算类'}
SCOPE_NAMES = {'demolish': '仅拆除', 'demolish_restore': '拆除并恢复', 'install': '仅安装人工', 'supply': '仅供货', 'supply_install': '供货并安装'}


def clean_name(text):
    """The item name without bracketed notes, spaces or line breaks."""
    text = re.sub(r'[（(【\[][^）)】\]]*[）)】\]]', '', str(text or ''))
    return re.sub(r'\s', '', text)[:40] or str(text or '').strip()[:40]


def craft_of(text):
    return '、'.join(word for word in CRAFT_WORDS if word in text) or PENDING


def spec_of(attributes):
    parts = [attributes['model'], attributes['power'] and attributes['power'] + 'W', attributes['temperature'] and attributes['temperature'] + 'K',
             attributes['size'] and attributes['size'] + '寸']
    return ' '.join(part for part in parts if part) or PENDING


def unit_of(unit):
    unit = str(unit or '').strip()
    if not unit:
        return PENDING
    return '㎡' if is_area_unit(unit) else unit


def dimensions(row):
    """The seven conditions of one line."""
    return {'名称': clean_name(row['item']), '工艺': craft_of(row['text']), '规格': spec_of(row['attributes']), '单位': unit_of(row['unit_value']),
            '供料范围': SCOPE_NAMES.get(row['scope'], PENDING), '含税': {'included': '含税', 'excluded': '不含税'}.get(row.get('tax'), PENDING),
            '阶段': STAGE_CLASSES.get(row['stage_label'], PENDING)}


def group_name(head, facts, *keys):
    return ' · '.join([head] + [facts[key] if facts[key] != PENDING else f'{key}{PENDING}' for key in keys])


# Differences that change what a line of work costs. A line carrying one is still useful, so it
# becomes an auxiliary reference under its own family, with the difference stated.
VARIANTS = {
    '拆除': (('含灯具配管', r'灯具|配管|管线|线管|废管|风口|机电', '含灯具或管线拆除，范围大于单纯拆吊顶'),
           ('含恢复', r'恢复|修复', '含恢复工作，范围大于拆除'),
           ('保护性拆除', r'保护性', '保护性拆除，工效低于普通拆除'),
           ('矿棉板', r'矿棉板', '原吊顶为矿棉板时适用'), ('格栅', r'格栅', '原吊顶为格栅时适用'),
           ('吸音板', r'吸音板', '原吊顶为吸音板时适用'), ('喷岩棉', r'岩棉', '原吊顶为喷岩棉时适用')),
    '安装': (('防水型', r'防水', '防水石膏板用于潮湿区域，普通办公区不等同'),
           ('含面层', r'乳胶漆|涂料|腻子', '含腻子或涂料面层，范围大于吊顶安装；不要再重复计乳胶漆'),
           ('含矿棉板', r'矿棉板', '混有矿棉板，材料不同')),
    '修复': (('特殊涂料', r'氟碳|耐高温|油漆|深咖', '材料不是普通乳胶漆'),
           ('防水型', r'防水', '防水型材料，用于潮湿区域，单价不等同普通乳胶漆'),
           ('含立面', r'立面', '含立面部分，部位与单纯吊顶不同'),
           ('其他部位', r'墙|梁|隔断', '部位不是吊顶'),
           ('新做', r'新做', '新做含基层清理、刮腻子和涂刷；是否等同本次修复，须按实际范围确认')),
}
REPAIR_WORDS = r'修复|恢复|原顶'
# Materials the requirement can ask for, which then stop being a difference.
REQUESTABLE = ('防水型', '矿棉板', '格栅', '吸音板', '喷岩棉', '保护性拆除')


def classify(step, row, requirement):
    """(family, tier, reason) of a line for a work step. 'core' prices the work as asked;
    'auxiliary' is real but differs in a stated way. A word the requirement itself uses is
    no difference."""
    action, label = step['action'], step['label']
    for name, pattern, reason in VARIANTS.get(action, ()):
        if name in REQUESTABLE and re.search(pattern, requirement):
            continue
        if re.search(pattern, row['text']):
            return f'{label}（{name}）', 'auxiliary', reason
    if action == '拆除':
        known = '石膏板' in row['text']
        return f'{label}（{"石膏板" if known else "材质未载明"}）', 'core', '原吊顶为石膏板时适用' if known else '历史价格未写明吊顶材质'
    if action == '修复' and not re.search(REPAIR_WORDS, row['text']):
        return f'{label}（普通乳胶漆整面涂饰）', 'auxiliary', '历史价格是整面涂饰，不是局部修复；修复按整面重涂计时可采用'
    return label, 'core', ''


def merged_facts(rows):
    """Conditions of a family that spans several item names: every value present is shown."""
    facts = {}
    for row in rows:
        for key, value in dimensions(row).items():
            facts.setdefault(key, [])
            if value not in facts[key]:
                facts[key].append(value)
    return {key: '、'.join(values[:4]) for key, values in facts.items()}

"""Engineering cost analysis: work breakdown, evidence checks, comparison and calculation.

The requirement is broken into priced work items by explicit rules. Each candidate price is
re-read from its original worksheet, so the header decides what a number means (tax basis,
reported or audited, brand). Only prices that cover the same work in the same unit are
comparable; related prices stay visible as references and never enter a statistic.

No model is involved. Every amount in the result is a source price, or quantity × price with
the formula recorded, and an item without enough evidence stays unpriced.
"""
import re
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from django.http import Http404
from backend.ingestion.unified_prices import canonical_unit
from . import evidence_groups, model_analysis, work_steps
from .services import number, pool

SCHEMA = 'RONGKE-COST-ESTIMATE-v1'
# Raised whenever the analysis rules change. A saved report keeps what it said, and a report
# from another version is marked outdated instead of being rewritten.
ENGINE_VERSION = '2026.11.1-comparability-3'
# A statistic needs three distinct prices from at least two independent projects or suppliers.
MIN_SAMPLES = 3
MIN_SOURCES = 2
WIDE_SPREAD = Decimal('1.5')
# Beyond this the cohort holds different products; its median describes nothing.
MAX_SPREAD = Decimal('3')
MAX_REFERENCES = 12
MAX_SOURCE_ROWS = 600
NO_SPEC = {'brand': '', 'power': '', 'model': ''}

PIECE_UNITS = {'个', '套', '盏', '只', '支', 'nos', 'no', 'nr', 'pcs', 'set', 'sets', 'ea'}
# name, words in price text, words that make a line about something else
FIXTURES = [
    ('筒灯', ('筒灯', '下照灯'), ('管路', '线路', '接触器', '灯带', '灯槽', '吊顶拆除')),
    ('射灯', ('射灯',), ('管路', '线路', '接触器', '灯带', '灯槽', '吊顶拆除')),
    ('灯盘', ('灯盘', '面板灯', '格栅灯'), ('管路', '线路', '接触器', '吊顶拆除')),
    ('吸顶灯', ('吸顶灯',), ('管路', '线路', '接触器')),
    ('开关', ('开关面板', '开关'), ('配电', '空开', '断路器', '箱')),
    ('插座', ('插座',), ('配电', '箱', '回路')),
    ('烟感', ('烟感',), ('主机', '模块')),
    ('喷淋头', ('喷淋头', '喷头'), ('管道', '管网')),
]
CHINESE_DIGITS = {'零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}
QUANTITY = re.compile(r'(\d+(?:\.\d+)?|[零一二两三四五六七八九十百]+)\s*(套|个|盏|只|支)')
OTHER_WORK = [
    ('吊顶开孔及修补', r'吊顶.*(开孔|修补)|开孔.*吊顶', '新旧灯具开孔尺寸不一致时才发生，须现场核对'),
    ('接线及通电调试', r'(灯|照明).*(调试|试亮|接线)', '可能已含在安装价内，须核对安装价的工作内容'),
    ('拆除物及垃圾清运', r'垃圾清运|垃圾外运|清运', '历史多按项计价，须按本次清运量确定'),
    ('现场成品保护', r'成品保护', '历史多按项或按面积计价，须按本次保护范围确定'),
    ('登高及措施费用', r'脚手架|登高|高空车', '与层高、施工时段和物业要求有关'),
]
SCOPE_LABELS = {'demolish': '仅拆除', 'demolish_restore': '拆除并恢复（含重新安装）', 'install': '仅安装人工',
                'install_unclear': '名称含安装，未注明是否含主材', 'supply': '仅供货', 'supply_install': '供货并安装',
                'unlabelled': '原表未注明供料或安装范围'}
CATEGORY_SCOPE = {'拆除': 'demolish', '供货': 'supply', '安装': 'install', '供货并安装': 'supply_install'}
STATUS_LABELS = {'priced': '可测算', 'scenario': '按规格分档测算', 'limited': '样本不足，仅列观察值',
                 'dispersed': '价差过大，不形成中位数', 'auxiliary_only': '无直接可比价，仅有辅助参考价', 'unpriceable': '无法可靠定价', 'pending': '待确认，不计入测算', 'unit_only': '工程量待确认，仅列单价'}


def q2(value):
    return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def money(value):
    return format(q2(value), 'f')


def chinese_number(text):
    if text.isdigit() or '.' in text:
        return Decimal(text)
    total, current = 0, 0
    for char in text:
        if char in CHINESE_DIGITS:
            current = CHINESE_DIGITS[char]
        elif char == '十':
            total += (current or 1) * 10
            current = 0
        elif char == '百':
            total += (current or 1) * 100
            current = 0
    return Decimal(total + current)


def wanted_spec(requirement):
    return product_attributes(requirement)


def product_attributes(text):
    """Brand words, model, power, colour temperature and size named in a text."""
    text = str(text or '')
    power = re.search(r'(?<![\d.])(\d+(?:\.\d+)?)\s*[Ww](?![A-Za-z])', text)
    temperature = re.search(r'(?<!\d)(\d{4})\s*[Kk](?![A-Za-z])', text)
    size = re.search(r'(\d(?:\.\d)?)\s*(?:寸|吋)', text)
    model = re.search(r'(?<![A-Za-z0-9])(?:L-?D-?\d+[A-Za-z]?|NLED[A-Za-z0-9]+|PAK[A-Za-z0-9]+)', text, re.I)
    brand = re.search(r'(?:Brand|品牌)\s*[:：]\s*([A-Za-z一-龥]+)', text)
    known = re.search(r'飞利浦|雷士|欧普|三雄|松下|西门子|奔豪|WAC|RISE|(?<![A-Za-z])JV(?![A-Za-z])', text, re.I)
    return {'power': power[1] if power else '', 'temperature': temperature[1] if temperature else '',
            'size': size[1] if size else '', 'model': re.sub(r'[-\s]', '', model[0]).upper() if model else '',
            'brand': (brand[1] if brand else known[0] if known else '')}


def power_band(power):
    if not power:
        return '功率未载明'
    value = Decimal(power)
    if value <= 6:
        return '6W及以下'
    if value <= 12:
        return '7-12W'
    return '13-20W' if value <= 20 else '20W以上'


def find_fixture(requirement):
    for name, words, _ in FIXTURES:
        if any(word in requirement for word in words):
            return name
    return ''


def fixture_items(requirement, name):
    match = QUANTITY.search(requirement)
    quantity = chinese_number(match[1]) if match else None
    unit = match[2] if match else '套'
    label = ('LED' if 'LED' in requirement.upper() else '') + name
    replace = any(word in requirement for word in ('更换', '替换', '换新', '改换'))
    demolish = replace or '拆' in requirement
    supply = replace or any(word in requirement for word in ('供货', '采购', '提供', '供应', '新灯'))
    install = replace or any(word in requirement for word in ('安装', '新装', '加装'))
    if not (demolish or supply or install):
        supply = install = True
    quantity_text = format(quantity.normalize(), 'f') if quantity is not None else ''
    basis = '需求明确' if quantity is not None else '需求未载明，须现场清点'
    items = []
    for wanted, category, title, note in ((demolish, '拆除', f'拆除旧{label}', '拆下旧灯具，不含新灯安装'),
                                          (supply, '供货', f'新{label}供货', '灯具主材及附件，不含人工'),
                                          (install, '安装', f'新{label}安装', '安装人工，不含主材和新增管线')):
        if wanted:
            items.append({'title': title, 'category': category, 'quantity': quantity_text, 'unit': unit,
                          'quantity_basis': basis, 'required': True, 'note': note})
    if replace or install:
        items += [{'title': title, 'category': '其他', 'quantity': '', 'unit': '项', 'quantity_basis': '待确认',
                   'required': False, 'note': note, 'pattern': pattern} for title, pattern, note in OTHER_WORK]
    return items


def step_items(requirement):
    """Work steps of a requirement without a countable fixture. An area in the requirement is
    a room size until each step is measured, so these quantities stay open."""
    return [{'title': step['label'], 'category': step['action'], 'quantity': '', 'unit': '㎡',
             'quantity_basis': '需按实际计量确定', 'required': True, 'note': '', 'step': step}
            for step in work_steps.split_steps(requirement)]


def decompose(requirement):
    name = find_fixture(requirement)
    return (fixture_items(requirement, name) if name else step_items(requirement)), name


def price_scope(text, material_list=False):
    """What one price covers, read from the words of the line itself."""
    if re.search('拆', text):
        return 'demolish_restore' if re.search('恢复|重新安装|重装|复装|并安装', text) else 'demolish'
    if re.search('人工安装|安装人工|安装费|人工费|仅安装', text):
        return 'install'
    if re.search(r'(提供|供应|供货|采购)(及|并|和|、)?(人工)?安装|供安|包工包料|安装形式', text):
        return 'supply_install'
    if '安装' in text:
        return 'install_unclear'
    if material_list or re.search('提供|供应|供货|采购', text):
        return 'supply'
    return 'unlabelled'


def is_piece_unit(unit):
    return str(unit or '').strip().lower().rstrip('.') in PIECE_UNITS


def price_stage(row):
    """Stage of the record, confirmed by the import or read from the file location."""
    stage, path = str(row.get('stage') or ''), str(row.get('path') or '')
    if row.get('audited'):
        return '审核价'
    if 'SETTLEMENT' in stage or '结算' in path:
        return '结算'
    if row.get('material_list') and 'CONTRACT' not in stage:
        return '物料报价'
    if 'CONTRACT' in stage or '合同' in path:
        return '合同'
    if 'BID' in stage or '投标' in path or '回标' in path:
        return '投标'
    if 'QUOTATION' in stage or '报价' in path:
        return '报价'
    return '测算' if '测算' in path else '阶段未确认'


def price_year(row):
    found = re.findall(r'(?<!\d)(20\d{2})(?:[01]\d[0-3]\d)?(?!\d)', str(row.get('path') or ''))
    return found[-1] if found else row.get('year') or ''


HEADER_WORDS = ('单价', '合价', '合计', '名称', '项目', '单位', '数量', '工程量', '品牌', '序号', '规格', '内容')


def cells_text(values):
    return ['' if value is None else str(value).replace('\n', ' ').strip() for value in values]


def header_of(table, target):
    """Nearest row above the record that reads as a table header, and the group row over it."""
    for row_id in range(target - 1, 0, -1):
        cells = table.get(row_id)
        if cells and sum(any(word in cell for word in HEADER_WORDS) for cell in cells if len(cell) < 24) >= 3:
            group, last = [], ''
            for cell in table.get(row_id - 1, []):
                last = cell or last
                group.append(last)
            return cells, group
    return [], []


def row_context(table, target, rate):
    """Meaning of one price from its original row: column label, brand, tax basis, other prices."""
    cells = table.get(target)
    if not cells:
        return {'read': False}
    headers, groups = header_of(table, target)
    def label_at(i):
        group = groups[i] if i < len(groups) and len(groups[i]) <= 12 else ''
        return (group + ' ' + (headers[i] if i < len(headers) else '')).strip()
    columns = [i for i, cell in enumerate(cells) if (value := number(cell)) is not None and rate is not None and abs(value - rate) < Decimal('0.000001')]
    labels = [label_at(i) for i in columns if any(w in label_at(i) for w in ('价', '报', '审'))] or [label_at(i) for i in columns]
    text = ' '.join(labels)
    context = {'read': True, 'rate_label': text[:60], 'audited': any(w in text for w in ('审核', '审定', '审计')),
               'reported': bool(re.search('上报|报审|送审', text)) and not any(w in text for w in ('审核', '审定', '审计'))}
    context['tax'] = 'excluded' if '不含税' in text else 'included' if '含税' in text else ''
    context['other_prices'] = []
    for i, cell in enumerate(cells):
        value, label = number(cell), label_at(i)
        if i not in columns and value is not None and any(w in label for w in ('单价', '报价')):
            context['other_prices'].append({'label': label[:40], 'value': format(value.quantize(Decimal('0.01')), 'f')})
    for i, header in enumerate(headers):
        cell = cells[i] if i < len(cells) else ''
        if '品牌' in header and cell not in ('', '-', '—', 'None'):
            context['brand'] = re.sub(r'^品牌\s*[:：]?\s*', '', cell).split()[0][:24] if re.sub(r'^品牌\s*[:：]?\s*', '', cell).split() else ''
        if '供应商' in header and cell:
            context['supplier'] = cell[:40]
        if '备注' in header and cell:
            context['remark'] = cell[:80]
        if '报价' in header and i in columns and header != '报价':
            context['supplier'] = context.get('supplier') or header.replace('报价', '')[:40]
        if '物料编号' in header and cell:
            context['material_code'] = cell[:24]
    context['material_list'] = any('物料编号' in header for header in headers)
    return context


def read_sources(rows):
    """Attach the original-row context to each record, opening every workbook once."""
    from backend.workbench.source_preview_views import located, verified
    from scripts.ingest_native_reorganized_excel import iter_workbook
    groups = defaultdict(list)
    for row in rows[:MAX_SOURCE_ROWS]:
        if row['kind'] not in ('NATIVE', 'PARTIAL', 'EXCEL'):
            continue
        try:
            _, path, sha, sheet, target = located(row['kind'], row['item_id'])
            groups[(str(path), sha)].append((row, sheet, int(target)))
        except (Http404, TypeError, ValueError):
            continue
    for (path, sha), members in groups.items():
        wanted = defaultdict(list)
        for row, sheet, target in members:
            wanted[sheet].append((row, target))
        try:
            from pathlib import Path
            resolved = verified(Path(path), sha)
            for name, stream, error in iter_workbook(resolved):
                if name not in wanted or error or stream is None:
                    continue
                last, table = max(t for _, t in wanted[name]), {}
                try:
                    for row_id, values in stream:
                        table[row_id] = cells_text(values)
                        if row_id >= last:
                            break
                except RuntimeError:
                    pass
                for row, target in wanted[name]:
                    row.update(row_context(table, target, row['rate_decimal']))
        except (Http404, OSError, ValueError, KeyError, RuntimeError):
            continue


def evidence_checks(row, category, wanted, unit):
    """One line per comparison condition; 'bad' blocks comparability, 'warn' needs confirmation."""
    text = row['text']
    brand = row.get('brand') or row['attributes']['brand']
    checks = [('品牌', brand or '原表未载明', 'ok' if brand else 'warn')]
    # A named requirement must be confirmed by the line; silence in the source does not satisfy it.
    if wanted['brand'] and wanted['brand'].casefold() not in brand.casefold():
        checks[0] = ('品牌', f'{brand or "未载明"}（本次要求{wanted["brand"]}）', 'bad')
    spec = ' '.join(filter(None, [row['attributes']['model'], row['attributes']['power'] and row['attributes']['power'] + 'W',
                                  row['attributes']['temperature'] and row['attributes']['temperature'] + 'K',
                                  row['attributes']['size'] and row['attributes']['size'] + '寸']))
    checks.append(('规格', spec or '原表未载明', 'ok' if spec else 'warn'))
    if wanted['power'] and wanted['power'] != row['attributes']['power']:
        checks[1] = ('规格', f'{spec or "未载明"}（本次要求{wanted["power"]}W）', 'bad')
    if wanted['model'] and wanted['model'] != row['attributes']['model']:
        checks[1] = ('规格', f'{spec or "未载明"}（本次要求{wanted["model"]}）', 'bad')
    same_unit = is_piece_unit(row['unit_value']) if unit != '㎡' else work_steps.is_area_unit(row['unit_value'])
    checks.append(('单位', str(row['unit_value'] or '未载明'), 'ok' if same_unit else 'bad'))
    scope = row['scope']
    checks.append(('供料范围', SCOPE_LABELS.get(scope, ''), 'ok' if scope == CATEGORY_SCOPE.get(category, scope) else 'bad'))
    craft = '、'.join(word for word in ('不含管线', '嵌入式', '吸顶', '可调角度', '定制', '甲指') if word in text)
    checks.append(('施工工艺', craft or '原表未载明', 'ok' if craft else 'warn'))
    checks.append(('价格阶段', row['stage_label'] + ('（上报未审）' if row.get('reported') else ''),
                   'bad' if row.get('reported') else 'warn' if row['stage_label'] in ('测算', '阶段未确认') else 'ok'))
    tax = {'included': '含税', 'excluded': '不含税'}.get(row.get('tax'), '税率未载明')
    checks.append(('含税口径', tax, 'ok' if row.get('tax') else 'warn'))
    return [{'name': name, 'value': value, 'state': state} for name, value, state in checks]


def prepare(rows, requirement):
    from .work_steps import project_folder
    building = re.search(r'([ABC])座', requirement)
    for row in rows:
        row['text'] = f"{row['item']} {'' if str(row['spec']) == 'UNKNOWN' else row['spec']}"
        row['attributes'] = product_attributes(row['text'])
        row['project_folder'] = project_folder(row)
        row['material_list'] = row.get('material_list') or '物料' in str(row.get('path')) or '物料' in str(row.get('sheet'))
        row['same_building'] = bool(building and building[0] in str(row.get('path')))
        row['price_year'] = price_year(row)
    return rows


def finish(row):
    """Fields that depend on the original-row context."""
    row['scope'] = price_scope(row['text'], row['material_list'])
    row['stage_label'] = price_stage(row)
    row['independent'] = (row.get('supplier') if row.get('supplier') and row['supplier'] != '未确认供应商' else '') or row['project_folder']
    attributes = row['attributes']
    row['product'] = row.get('material_code') or attributes['model'] or re.sub(r'\s', '', str(row['spec']))[:60] or row['item']
    return row


def one_per_source_row(rows):
    """Tax-inclusive and exclusive, or reported and audited, columns of one row are one price."""
    best = {}
    for row in rows:
        key = (row['sha'], row['sheet'], str(row['row']))
        rank = (bool(row.get('audited')), row.get('tax') == 'included', not row.get('reported'))
        if key not in best or rank > best[key][0]:
            best[key] = (rank, row)
    return [row for _, row in best.values()]


def sample_pointer(row, checks, duplicates=0):
    fields = ('key', 'kind', 'item_id', 'fingerprint', 'item', 'spec', 'unit_value', 'rate', 'path', 'sheet', 'row', 'sha',
              'source_url', 'project_folder', 'same_building', 'stage_label', 'independent', 'product', 'price_year')
    return {**{key: row.get(key) for key in fields}, 'rate2': money(row['rate_decimal']), 'duplicates': duplicates,
            'brand': row.get('brand') or row['attributes']['brand'], 'power': row['attributes']['power'],
            'model': row['attributes']['model'], 'tax': row.get('tax') or '', 'other_prices': row.get('other_prices', []),
            'rate_label': row.get('rate_label', ''), 'remark': row.get('remark', ''), 'checks': checks,
            'previewable': row['kind'] in ('NATIVE', 'PARTIAL', 'EXCEL')}


def difference_notes(low, high):
    """Conditions that differ between the lowest and highest sample; no cause is asserted."""
    notes = []
    for label, key in (('品牌', 'brand'), ('型号', 'model'), ('功率', 'power'), ('价格阶段', 'stage_label'), ('项目或供应商', 'independent'), ('年份', 'price_year')):
        left, right = low.get(key) or '未载明', high.get(key) or '未载明'
        if left != right:
            notes.append(f'{label}：{left} / {right}')
    return notes


def within_source(samples):
    """One project or supplier holding several prices for the same work, with where each sits."""
    prices = defaultdict(dict)
    for sample in samples:
        prices[sample['independent']].setdefault(sample['rate2'], sample['path'].replace('\\', '/').rsplit('/', 1)[-1])
    return [{'source': source, 'prices': sorted(found, key=Decimal), 'files': [found[price] for price in sorted(found, key=Decimal)]}
            for source, found in prices.items() if len(found) > 1]


def cohort_summary(name, members, by_product=True):
    """Distinct prices of one cohort. Repeats of a price in one project or supplier count once;
    labour has no product, so there the project and the price alone identify a sample."""
    merged = {}
    for row, checks in members:
        key = (row['independent'], money(row['rate_decimal']), row['product'] if by_product else '')
        if key in merged:
            merged[key]['duplicates'] += 1
        else:
            merged[key] = sample_pointer(row, checks)
    return summarise(name, merged.values(), len(members))


def summarise(name, rows, records):
    """Range, median and differences of a set of distinct prices; rerun when the set changes."""
    samples = sorted(rows, key=lambda s: (Decimal(s['rate2']), s['independent']))
    values = [Decimal(s['rate2']) for s in samples]
    count = len(values)
    sources = len({s['independent'] for s in samples})
    summary = {'name': name, 'records': records, 'samples': count, 'sources': sources, 'rows': samples,
               'reliable': count >= MIN_SAMPLES and sources >= MIN_SOURCES}
    if count:
        middle = (values[count // 2] + values[(count - 1) // 2]) / 2
        spread = values[-1] / values[0]
        summary['dispersed'] = spread > MAX_SPREAD
        # A cohort of unnamed products is not one product, however close its prices are.
        summary['reliable'] = summary['reliable'] and not summary['dispersed'] and '未载明' not in name
        nearby = sorted(Decimal(s['rate2']) for s in samples if s['same_building'])
        summary['building_prices'] = [money(value) for value in nearby]
        summary['within_source'] = within_source(samples)
        summary.update(low=money(values[0]), median=money(middle), high=money(values[-1]), spread=format(spread.quantize(Decimal('0.01')), 'f'),
                       wide=spread > WIDE_SPREAD, differences=difference_notes(samples[0], samples[-1]),
                       outliers=[s['rate2'] for s in samples if count >= MIN_SAMPLES and (Decimal(s['rate2']) > middle * 2 or Decimal(s['rate2']) < middle / 2)],
                       taxes=sorted({{'included': '含税', 'excluded': '不含税'}.get(s['tax'], '税率未载明') for s in samples}),
                       stages=sorted({s['stage_label'] for s in samples}), low_row=samples[0]['key'], high_row=samples[-1]['key'],
                       same_building=sum(1 for s in samples if s['same_building']))
    return summary


def cohort_name(row, wanted):
    attributes = row['attributes']
    if row['material_list']:
        brand = row.get('brand') or attributes['brand'] or '品牌未载明'
        return f'零星物料报价 {brand} {power_band(attributes["power"])}'
    return '工程项目供货 ' + (attributes['model'] or '型号未载明')


def vocabulary(name, item=None):
    """Words naming the work, and words that make a line about something else."""
    for fixture, words, blocked in FIXTURES:
        if fixture == name:
            return words, blocked
    return tuple((item or {}).get('words', ())), ()


def same_unit(row, item):
    if work_steps.is_area_unit(item['unit']):
        return work_steps.is_area_unit(row['unit_value'])
    if is_piece_unit(item['unit']) or not item['unit']:
        return is_piece_unit(row['unit_value'])
    return canonical_unit(row['unit_value']) == canonical_unit(item['unit'])


def comparison_group(row, item, wanted):
    """The group a price belongs to. Fixtures keep their product tier and labour its work item;
    other work is grouped by item name and workmanship."""
    facts = evidence_groups.dimensions(row)
    if item['category'] == '供货':
        return evidence_groups.group_name(cohort_name(row, wanted), facts, '阶段', '含税'), facts
    if 'step' in item or item.get('words'):
        return evidence_groups.group_name(facts['名称'], facts, '工艺', '单位', '供料范围', '阶段', '含税'), facts
    # Labour is one work item across products, so no single line's name or model describes it.
    facts.update({'名称': item['title'], '规格': evidence_groups.PENDING})
    return evidence_groups.group_name(item['title'], facts, '阶段', '含税'), facts


def relevant_rows(rows, name, items=()):
    """Lines about the fixture, and wider demolition or lump-sum lines that mention lamps."""
    if not name:
        words = {word for item in items for word in item.get('words', ())}
        return [row for row in rows if any(word in row['text'] for word in words)]
    words = vocabulary(name)[0]
    return [row for row in rows if any(word in row['text'] for word in words)
            or ('灯' in name and '灯具' in row['text'] and '拆' in row['text'])]


def reference_reason(row, item, name):
    """Why a related price cannot be compared; '' when it is comparable."""
    words, blockers = vocabulary(name, item)
    if not any(word in row['item'] for word in words):
        return '名称未单列本工序，只在特征描述或打包范围中提到'
    if any(word in row['item'] for word in blockers):
        return '打包了其他工作内容'
    if not same_unit(row, item):
        return f'按“{row["unit_value"] or "未载单位"}”计价，不能换算为本次单位'
    if row['scope'] != CATEGORY_SCOPE[item['category']]:
        return f'计价范围不同：{SCOPE_LABELS[row["scope"]]}'
    if row.get('reported'):
        return '施工方上报价，未经审核'
    return ''


def unpriced_status(cohorts):
    kept = [cohort for cohort in cohorts if not cohort.get('rejected')]
    if not kept:
        return 'unpriceable'
    return 'dispersed' if any(cohort.get('dispersed') for cohort in kept) else 'limited'


def assess_item(item, rows, name, wanted):
    """Split one work item's prices into comparable cohorts and references."""
    related = []
    for row in rows:
        if item['category'] == '拆除' and row['scope'] not in ('demolish', 'demolish_restore'):
            continue
        if item['category'] == '安装' and row['scope'] not in ('install', 'install_unclear'):
            continue
        if item['category'] == '供货' and row['scope'] not in ('supply', 'supply_install', 'unlabelled'):
            continue
        if not name and not any(word in row['text'] for word in item.get('words', ())):
            continue
        related.append(row)
    cohorts, dimensions, references, reasons = defaultdict(list), {}, [], Counter()
    # A named brand or model describes the lamp, not the labour around it.
    named = wanted if item['category'] == '供货' else NO_SPEC
    for row in related:
        checks = evidence_checks(row, item['category'], named, item['unit'])
        reason = reference_reason(row, item, name)
        conflict = next((c for c in checks if c['state'] == 'bad' and c['name'] in ('品牌', '规格')), None)
        if conflict and not reason:
            reason = f'{conflict["name"]}不符：{conflict["value"]}'
        if reason:
            reasons[reason.split('：')[0]] += 1
            references.append({**sample_pointer(row, checks), 'reason': reason})
        else:
            group, facts = comparison_group(row, item, wanted)
            cohorts[group].append((row, checks))
            dimensions[group] = facts
    summaries = sorted(({**cohort_summary(key, members, item['category'] == '供货'), 'dimensions': dimensions[key]} for key, members in cohorts.items()),
                       key=lambda c: (not c['reliable'], -c['samples'], Decimal(c.get('median', '0'))))
    seen, unique = set(), []
    words = vocabulary(name, item)[0]
    closest = lambda r: (not any(word in r['item'] for word in words), not is_piece_unit(r['unit_value']), not r['same_building'], Decimal(r['rate2']))
    for reference in sorted(references, key=closest):
        key = (reference['item'], reference['rate2'], reference['project_folder'])
        if key not in seen:
            seen.add(key)
            unique.append(reference)
    item.update(cohorts=summaries, references=unique[:MAX_REFERENCES], reference_records=len(references),
                reference_distinct=len(unique), reference_reasons=dict(reasons))
    return settle(item)


def settle(item):
    """Counts and pricing status of a work item, from the cohorts it holds now."""
    cohorts = item['cohorts']
    reliable = [c for c in cohorts if c['reliable'] and c.get('tier') != 'auxiliary']
    item['comparable_records'] = sum(c['records'] for c in cohorts)
    item['comparable_samples'] = sum(c['samples'] for c in cohorts)
    item['comparable_sources'] = len({s['independent'] for c in cohorts for s in c['rows']})
    item['usable_samples'] = sum(c['samples'] for c in reliable)
    item['reliable_cohorts'] = len(reliable)
    if not reliable:
        item['status'] = 'auxiliary_only' if any(c['reliable'] for c in cohorts) else unpriced_status(cohorts)
    elif not item['quantity']:
        item['status'] = 'unit_only'
    else:
        item['status'] = 'priced' if len(reliable) == 1 else 'scenario'
    item['status_label'] = STATUS_LABELS[item['status']]
    return item


def apply_review(items, review):
    """The model may narrow what the program accepted, never widen it: a comparable price it
    rejects leaves the statistics, a price the program rejected stays out whatever it says."""
    disagreements = 0
    for item in items:
        if not item['required']:
            continue
        # One line can serve two work items; a verdict belongs to the item it was judged for.
        verdicts = review['reviews'].get(item['title'], {})
        item['excluded'] = item.get('excluded', [])
        item['craft_analysis'] = review['analysis'].get(item['title'], '')
        for cohort in item['cohorts']:
            verdict = verdicts.get(cohort['name'])
            if verdict:
                cohort['verdict'] = verdict
                if verdict['class'] != '可比':
                    cohort['reliable'] = False
                    cohort['rejected'] = True
                elif cohort.get('tier') == 'auxiliary' and review.get('full'):
                    # With the prices in view the model may overrule a keyword rule; both reasons stay visible.
                    cohort.update(tier='core', promoted=True, rule_reason=cohort.get('tier_reason', ''),
                                  tier_reason=f'模型判定可比：{verdict["reason"]}（规则初判：{cohort.get("tier_reason", "")}）')
        pick = review.get('picks', {}).get(item['title'])
        if pick:
            source = next((c for c in item['cohorts'] if c['name'] == pick.get('group')), None)
            row = next((r for c in item['cohorts'] for r in c['rows'] if r['key'] == pick.get('row')), None) or next((r for r in item['references'] if r['key'] == pick.get('row')), None)
            label = (source.get('family') or source['name'].split(' · ')[0]) if source else (row['item'][:30] if row else '')
            if source and not source['reliable']:
                # The model may use a group the statistics could not, but the reader must see why it is weak.
                gap = '价差' + str(source.get('spread')) + '倍' if source.get('dispersed') else f'{source["samples"]}个价格、{source["sources"]}个来源'
                pick = {**pick, 'reason': f'{pick["reason"]}（该组未满足统计条件：{gap}，只宜作占位价）'}
            elif not source:
                pick = {**pick, 'reason': f'{pick["reason"]}（单条价格，只宜作占位价）'}
            item['model_pick'] = {**pick, 'label': label, 'stage': source['dimensions'].get('阶段', '') if source else (row or {}).get('stage_label', ''),
                                  'samples': source['samples'] if source else 1, 'sources': source['sources'] if source else 1,
                                  'source_url': (row or {}).get('source_url', ''),
                                  'amount': money(Decimal(item['quantity']) * Decimal(pick['price'])) if item['quantity'] else ''}
        item['cohorts'].sort(key=lambda c: (not c['reliable'], -c['samples']))
        for reference in list(item['references']):
            verdict = verdicts.get(reference['key'])
            if not verdict:
                continue
            reference['verdict'] = verdict
            if verdict['class'] == '不适用':
                item['references'].remove(reference)
                item['excluded'].append({**reference, 'reason': f'模型复核为不适用：{verdict["reason"]}'})
            elif verdict['class'] == '可比':
                disagreements += 1
        item['reference_distinct'] = len(item['references'])
        settle(item)
    return disagreements


STAGE_ORDER = {'合同结算类': 0, '报价类': 1, '测算类': 2}


def assess_step(item, rows, requirement):
    """Area-measured work: same step and unit, and no cited scope difference in the line."""
    step = item.pop('step')
    groups, tiers, references, reasons = defaultdict(list), {}, [], Counter()
    # One priced item recurs across sheets, often with its description on only one of them.
    described = {}
    for row in rows:
        key = (row['project_folder'], row['item'].strip(), money(row['rate_decimal']))
        if len(row['text']) > len(described.get(key, '')):
            described[key] = row['text']
    for row in rows:
        if not work_steps.line_belongs(step, row['item']):
            continue
        notes = work_steps.scope_notes(requirement, row)
        reason = ('按“' + str(row['unit_value']) + '”计价，不能与元/㎡比较') if not work_steps.is_area_unit(row['unit_value']) else (notes[0] if notes else '')
        checks = evidence_checks(row, '', NO_SPEC, '㎡')
        if reason:
            reasons[reason.split('（')[0]] += 1
            references.append({**sample_pointer(row, checks), 'reason': reason})
        else:
            full = described[(row['project_folder'], row['item'].strip(), money(row['rate_decimal']))]
            family, tier, reason = evidence_groups.classify(step, {**row, 'text': full}, requirement)
            facts = evidence_groups.dimensions(row)
            group = evidence_groups.group_name(family, facts, '单位', '阶段', '含税')
            groups[group].append((row, checks))
            tiers[group] = (family, tier, reason)
    summaries = sorted(({**cohort_summary(key, members, False), 'dimensions': evidence_groups.merged_facts([row for row, _ in members]),
                         'family': tiers[key][0], 'tier': tiers[key][1], 'tier_reason': tiers[key][2]} for key, members in groups.items()),
                       key=lambda c: (c['tier'] == 'auxiliary', '整面涂饰' not in c['family'], not c['reliable'], STAGE_ORDER.get(c['dimensions']['阶段'], 9), -c['samples']))
    references.sort(key=lambda r: (not r['same_building'], r['reason'], Decimal(r['rate2'])))
    # The same line in several sheets of a project is one reference.
    unique = list({(r['item'], r['rate2'], r['project_folder']): r for r in reversed(references)}.values())[::-1]
    item.update(cohorts=summaries, references=unique[:MAX_REFERENCES], reference_records=len(references),
                reference_distinct=len(unique), reference_reasons=dict(reasons))
    return settle(item)


def assess_other(item, rows):
    """Other necessary work is listed with what history holds, and never added to a total."""
    pattern = item.pop('pattern')
    hits = [row for row in rows if re.search(pattern, row['item'])]
    hits.sort(key=lambda r: (not r['same_building'], r['rate_decimal']))
    seen, unique = set(), []
    for row in hits:
        key = (row['item'], money(row['rate_decimal']), row['project_folder'])
        if key not in seen:
            seen.add(key)
            unique.append({**sample_pointer(row, []), 'reason': item['note']})
    item.update(cohorts=[], references=unique[:5], reference_records=len(hits), reference_distinct=len(unique),
                reference_reasons={}, comparable_records=0, comparable_samples=0, comparable_sources=0, reliable_cohorts=0,
                usable_samples=0, status='pending', status_label=STATUS_LABELS['pending'])
    return item


def amount_line(title, quantity, unit, cohort):
    """Quantity × the cohort's low, median and high price, with the formula kept."""
    line = {'title': title, 'quantity': quantity, 'unit': unit, 'basis': cohort['name'], 'samples': cohort['samples'], 'sources': cohort['sources']}
    for key in ('low', 'median', 'high'):
        line['unit_' + key] = cohort[key]
        line['amount_' + key] = money(Decimal(quantity) * Decimal(cohort[key]))
        line['formula_' + key] = f'{quantity} × {cohort[key]}'
    return line


def calculate(items):
    """Priced items, supply scenarios and what is missing. A total exists only when every
    required item has a reliable price and a confirmed quantity."""
    required = [i for i in items if i['required']]
    lines, scenarios, gaps = [], [], []
    for item in required:
        reliable = [c for c in item['cohorts'] if c['reliable']]
        if item['status'] == 'priced':
            lines.append(amount_line(item['title'], item['quantity'], item['unit'], reliable[0]))
        elif item['status'] == 'scenario':
            continue
        else:
            gaps.append({'title': item['title'], 'reason': STATUS_LABELS[item['status']]})
    fixed = {key: sum((Decimal(line['amount_' + key]) for line in lines), Decimal(0)) for key in ('low', 'median', 'high')}
    open_items = [item for item in required if item['status'] == 'scenario']
    for item in open_items:
        for cohort in (c for c in item['cohorts'] if c['reliable']):
            line = amount_line(item['title'], item['quantity'], item['unit'], cohort)
            parts = [line['formula_median']] + [priced['formula_median'] for priced in lines]
            scenarios.append({**line, 'name': cohort['name'], 'condition': cohort.get('tier_reason', ''), 'subtotal_formula': ' + '.join(parts),
                              **{'subtotal_' + key: money(fixed[key] + Decimal(line['amount_' + key])) for key in ('low', 'median', 'high')}})
    result = {'lines': lines, 'scenarios': scenarios, 'gaps': gaps, 'open_items': [i['title'] for i in open_items],
              'fixed_subtotal': {key: money(value) for key, value in fixed.items()} if lines else None}
    complete = bool(required) and not gaps and not open_items and all(item['quantity'] for item in required)
    result['total'] = {key: money(value) for key, value in fixed.items()} if complete else None
    return result


def recheck(cost):
    """Recomputes every amount from its recorded quantity and price."""
    for line in list(cost['lines']) + list(cost['scenarios']):
        for key in ('low', 'median', 'high'):
            if money(Decimal(line['quantity']) * Decimal(line['unit_' + key])) != line['amount_' + key]:
                return False
    return True


def tier_condition(cohort):
    """What a fixture supply tier actually is, from the lines inside it."""
    brands = sorted({row['brand'].split()[0] for row in cohort['rows'] if row['brand']})
    powers = sorted({row['power'] + 'W' for row in cohort['rows'] if row['power']})
    text = ('品牌 ' + '、'.join(brands) if brands else '品牌未载明') + ('，功率 ' + '、'.join(powers) if powers else '，功率未全部载明')
    return f'历史工程项目的设计指定灯具（{text}）；选用同型号时适用，普通品牌替换不适用'


def adoption(items):
    """The answer an estimator wants per work item: what can be used, on what condition."""
    output = []
    for item in items:
        if not item['required']:
            continue
        unit = item['unit']
        core = [c for c in item['cohorts'] if c['reliable'] and c.get('tier') != 'auxiliary']
        auxiliary = [c for c in item['cohorts'] if c['reliable'] and c.get('tier') == 'auxiliary'][:3]
        rows = []
        pick = item.get('model_pick')
        if pick:
            amount = (f'{item["quantity"]} × {pick["price"]} = {pick["amount"]} 元' if item['quantity'] else f'工程量确认后：工程量 × {pick["price"]}')
            basis = {'low': '最低价', 'median': '中位价', 'high': '最高价', 'row': '单条价格'}.get(pick['basis'], '')
            rows.append({'level': '模型建议', 'name': f'{pick["label"]}（{basis}）', 'stage': pick['stage'], 'low': pick['price'], 'median': pick['price'], 'high': pick['price'],
                         'samples': pick['samples'], 'sources': pick['sources'], 'condition': pick['reason'], 'amount': amount})
        for level, cohort in [('可采用', c) for c in core] + [('辅助参考', c) for c in auxiliary]:
            pending = [key for key in ('含税', '供料范围') if '待确认' in cohort['dimensions'].get(key, '')]
            condition = cohort.get('tier_reason') or ''
            if pending:
                condition = '；'.join(filter(None, [condition, '、'.join(pending) + '待确认']))
            amount = (f'{item["quantity"]} × {cohort["median"]} = {money(Decimal(item["quantity"]) * Decimal(cohort["median"]))} 元' if item['quantity']
                      else f'工程量确认后：工程量 × {cohort["median"]}')
            rows.append({'level': level, 'name': cohort.get('family') or cohort['name'].split(' · ')[0], 'stage': cohort['dimensions'].get('阶段', ''), 'low': cohort['low'], 'median': cohort['median'], 'high': cohort['high'],
                         'samples': cohort['samples'], 'sources': cohort['sources'], 'condition': condition, 'amount': amount})
        near = next((r for r in item['references'] if is_piece_unit(r['unit_value']) or work_steps.is_area_unit(r['unit_value'])), None)
        listed = [row for c in item['cohorts'] if c['name'].startswith('零星物料报价') for row in c['rows']]
        note = ''
        if listed:
            values = [Decimal(row['rate2']) for row in listed]
            note = f'普通品牌替换不使用上述价格：零星物料报价 {money(min(values))} 至 {money(max(values))} 元，差异来自品牌和型号，须按选定型号取价。'
        output.append({'title': item['title'], 'unit': unit, 'status': item['status_label'], 'rows': rows, 'note': note,
                       'gap': '' if rows else (f'暂无可用单价。最接近的价格：{near["item"][:20]} {near["rate2"]} 元/{near["unit_value"]}（{near["reason"]}）' if near else '暂无可用单价，历史资料中没有相关价格。')})
    return output


def cost_basis(cost, items):
    """How the amounts were reached and what they leave out, in the estimator's terms."""
    lines = []
    for line in cost['lines']:
        lines.append(f'{line["title"]}：{line["formula_low"]} = {line["amount_low"]} 元（最低价）；{line["formula_median"]} = {line["amount_median"]} 元（中位价）。')
    for scenario in cost['scenarios']:
        lines.append(f'{scenario["name"].split(" · ")[0]}：{scenario["subtotal_formula"]} = {scenario["subtotal_median"]} 元（各分项取中位价）。')
    if cost['scenarios']:
        lines.append('多行小计是不同规格假设，彼此不相加；区间两端是不同档位的中位价，不是最低价和最高价。')
    left = [gap['title'] for gap in cost['gaps']] + [item['title'] for item in items if not item['required']]
    if left:
        lines.append('未计入：' + '、'.join(left) + '。')
    if not cost['lines'] and not cost['scenarios']:
        lines.append('工程量未确认，本报告不计算金额；确认后按“工程量 × 可采用单价”计算。')
    return lines


def reference_sensitivity(items):
    """Single per-piece references of an unpriced item, shown apart and never added in."""
    output = []
    for item in items:
        if not item['required'] or item['status'] not in ('unpriceable', 'limited', 'dispersed') or not item['quantity']:
            continue
        rows = [s for c in item['cohorts'] for s in c['rows']] or [r for r in item['references'] if is_piece_unit(r['unit_value'])]
        for row in rows[:3]:
            output.append({'title': item['title'], 'rate': row['rate2'], 'unit': row['unit_value'], 'amount': money(Decimal(item['quantity']) * Decimal(row['rate2'])),
                           'formula': f'{item["quantity"]} × {row["rate2"]}', 'source': row['item'], 'stage': row['stage_label'],
                           'project': row['project_folder'], 'reason': row.get('reason') or '样本不足', 'key': row['key']})
    return output


def bundled_check(rows, name, items):
    """Whole-lamp prices (supply and install, or range not stated) to cross-check a supply plus
    install sum. Lines that bundle other work are left out."""
    supply = next((i for i in items if i['category'] == '供货'), None)
    if not supply or not any(i['category'] == '安装' for i in items):
        return None
    blockers = vocabulary(name)[1]
    seen, values = set(), []
    for row in rows:
        if row['scope'] not in ('supply_install', 'unlabelled') or not is_piece_unit(row['unit_value']) or any(word in row['item'] for word in blockers):
            continue
        key = (row['independent'], money(row['rate_decimal']))
        if key not in seen:
            seen.add(key)
            values.append({**sample_pointer(row, []), 'scope_label': SCOPE_LABELS[row['scope']]})
    values.sort(key=lambda r: Decimal(r['rate2']))
    return {'rows': values[:10], 'count': len(values), 'low': values[0]['rate2'], 'high': values[-1]['rate2']} if values else None


def questions(items, wanted, name):
    output = []
    if any(i['required'] and not i['quantity'] for i in items):
        output.append('工程量：请按现场清点数量确认各分项工程量，不能用房间面积直接替代。')
    if name:
        if not (wanted['brand'] or wanted['model'] or wanted['power']):
            output.append('灯具规格：请确认品牌、型号、功率、色温和开孔尺寸；不确认时供货价只能按档位给出区间。')
        output += ['供料方式：新灯具由施工方供货，还是甲方提供？甲供时不计供货费用。',
                   '开孔与吊顶：新灯开孔是否与旧灯一致？不一致时会产生吊顶开孔及修补。',
                   '施工条件：是否夜间施工、是否需要登高设施，旧灯具是否需回收或外运？',
                   '计税口径：本次预算按含税还是不含税？多数历史工程价未载明税率。']
    else:
        output += ['税费口径：报价是否含税？税率是多少？', '供料范围：材料由施工方还是甲方提供？是否含人工？',
                   '施工规格与工艺：须对照原清单确认材料、层数、品牌和遍数。']
    return output


def risks(items, cost):
    output = []
    for item in items:
        if item['required'] and item['status'] in ('unpriceable', 'limited', 'dispersed'):
            output.append(f'{item["title"]}：{STATUS_LABELS[item["status"]]}，可比价格 {item["comparable_samples"]} 个，未计入测算；'
                          f'另有 {item["reference_distinct"]} 个相关价格计价范围或单位不同，只作参考。')
        reliable = [cohort for cohort in item['cohorts'] if cohort['reliable']]
        for cohort in reliable:
            if cohort['wide']:
                output.append(f'{cohort["name"]}：最高价是最低价的 {cohort["spread"]} 倍，取价前须核对工作内容，不宜直接用中位数。')
            for held in cohort.get('within_source', []):
                output.append(f'{held["source"]}：同一项目或供应商内有 {len(held["prices"])} 个不同价格（{"、".join(held["prices"])}），原因须回到各批次合同核对。')
        dispersed = [cohort['name'] for cohort in item['cohorts'] if cohort.get('dispersed')]
        if dispersed:
            output.append(f'{item["title"]}：{len(dispersed)} 个档位内价差超过 {MAX_SPREAD} 倍，已不形成中位数，只列观察值。')
        if any(cohort['taxes'] != ['含税'] for cohort in reliable):
            output.append(f'{item["title"]}：部分价格未载明是否含税，结果未做税率换算。')
    output.append('测算不含管理费、利润、税金调整及措施费，除非原始价格本身已包含；历史价格未按年份调价。')
    output.append('各价格来自原始资料，但多数未经业务确认；本报告是造价参考，不是批准价或合理价结论。')
    return output


def conclusions(requirement, items, cost, bundled):
    output = []
    required = [i for i in items if i['required']]
    priced = [i for i in required if i['status'] in ('priced', 'scenario', 'unit_only')]
    output.append(f'本次工程拆解为 {len(required)} 个必要分项，{len(priced)} 个有可靠历史价格依据。')
    if cost['total']:
        output.append(f'费用测算合计 {cost["total"]["low"]} 至 {cost["total"]["high"]} 元，中位 {cost["total"]["median"]} 元。')
    else:
        reasons = [f'{gap["title"]}（{gap["reason"]}）' for gap in cost['gaps']]
        reasons += [f'{title}（须先确认规格）' for title in cost['open_items']]
        output.append('现有证据不足以形成完整总价：' + '；'.join(reasons) + '。系统未编造单价或总价。')
    for item in required:
        if item['status'] == 'auxiliary_only':
            output.append(f'{item["title"]}：没有直接可比的历史价格，只有辅助参考价，须按适用条件取用。')
    for line in cost['lines']:
        output.append(f'{line["title"]}：单价 {line["unit_low"]} 至 {line["unit_high"]} 元/{line["unit"]}，中位 {line["unit_median"]} 元，'
                      f'按 {line["quantity"]}{line["unit"]} 测算 {line["amount_low"]} 至 {line["amount_high"]} 元（{line["samples"]} 个有效样本，{line["sources"]} 个独立来源）。')
    for item in required:
        if item['status'] == 'unit_only':
            for cohort in [c for c in item['cohorts'] if c['reliable'] and c.get('tier') != 'auxiliary'][:3]:
                output.append(f'{item["title"]}：{cohort.get("family") or cohort["name"]}（{cohort["dimensions"]["阶段"]}），{cohort["low"]} 至 {cohort["high"]} 元/{item["unit"]}，中位 {cohort["median"]} 元（{cohort["samples"]} 个有效价格，{cohort["sources"]} 个独立来源）。工程量待确认，未计算金额。')
    if cost['scenarios']:
        low = min(cost['scenarios'], key=lambda s: Decimal(s['subtotal_median']))
        high = max(cost['scenarios'], key=lambda s: Decimal(s['subtotal_median']))
        scope = '已定价分项合计' if cost['lines'] else '供货费用'
        output.append(f'按设计指定灯具规格分档，{scope}中位值从 {low["subtotal_median"]} 元（{low["name"].split(" · ")[0]}）到 {high["subtotal_median"]} 元（{high["name"].split(" · ")[0]}）。这是不同规格假设的结果，不含未计入分项，普通品牌替换不适用，确认型号后只取一档。')
    for item in required:
        if item['category'] == '安装':
            nearby = {price for cohort in item['cohorts'] if cohort['reliable'] and cohort.get('tier') != 'auxiliary' for price in cohort.get('building_prices', [])}
            if nearby:
                output.append(f'{item["title"]}的同楼座历史价为 {"、".join(sorted(nearby, key=Decimal))} 元，可优先参考。')
    for item in required:
        listed = [cohort for cohort in item['cohorts'] if cohort['name'].startswith('零星物料报价')]
        if listed:
            values = [Decimal(s['rate2']) for cohort in listed for s in cohort['rows']]
            usable = sum(1 for cohort in listed if cohort['reliable'])
            output.append(f'零星物料报价有 {len(values)} 个有效价格、{len(listed)} 个品牌功率档，单价 {money(min(values))} 至 {money(max(values))} 元，'
                          f'其中 {usable} 个档位满足可比条件；用于维修替换时须按具体品牌型号取价。')
    if bundled:
        output.append(f'包工包料或未注明范围的整灯价格 {bundled["count"]} 个，{bundled["low"]} 至 {bundled["high"]} 元，可用于校核“供货+安装”的单价水平，不计入测算。')
    return output


def merge_plan(items, plan):
    """The model's breakdown adds material, specification and open work to the rule items, or
    supplies the items when the rules found none. A quantity it gives was stated in the text."""
    if not items:
        return [{**item, 'required': item['category'] != '其他', 'unit': item['unit'] or '套', 'category': item['category'],
                 'quantity_basis': '需求明确' if item['quantity'] else '需求未载明，须现场确认', 'pattern': '|'.join(map(re.escape, item['words'])) or '$^'}
                for item in plan['work_items']]
    for item in items:
        match = next((m for m in plan['work_items'] if m['category'] == item['category']), None)
        if match:
            # The rule note states what the historical price covers, so it is not reworded.
            item.update(material=match['material'], specification=match['specification'])
    known = {item['title'] for item in items}
    items += [{**m, 'required': False, 'quantity': '', 'unit': m['unit'] or '项', 'quantity_basis': '待确认', 'pattern': '|'.join(map(re.escape, m['words'])) or '$^'}
              for m in plan['work_items'] if m['category'] == '其他' and m['title'] not in known and not any(m['title'] in t or t in m['title'] for t in known)]
    return items


def build(actor, requirement, filters, allowed_pdf=None, *, remote_authorized=False):
    """The estimate section of a report; {'work_items': []} when nothing can be broken down."""
    from backend.suppliers.models import Supplier
    names = list(Supplier.objects.values_list('name', flat=True)) if remote_authorized and not model_analysis.full_data() else []
    run = model_analysis.Run(requirement, remote_authorized, names)
    plan = run.breakdown()
    items, name = decompose(requirement)
    if plan:
        items = merge_plan(items, plan)
    if not items:
        return {'schema': SCHEMA, 'work_items': [], 'model_run': run.finish()}
    scope = {key: value for key, value in filters.items() if key in ('project', 'year_from', 'year_to') and value}
    rows = pool(actor, scope, allowed_pdf)
    prepare(rows, requirement)
    # Test records entered for the simulated acceptance are not market prices.
    rows = [row for row in rows if not row['item'].startswith('【模拟')]
    wanted = wanted_spec(requirement)
    stepped = any('step' in item for item in items)
    if name or not stepped:
        focus = relevant_rows(rows, name, items)
    else:
        steps = [item['step'] for item in items if 'step' in item]
        focus = [row for row in rows if any(work_steps.line_belongs(step, row['item']) for step in steps)]
    read_sources(focus)
    prepare(focus, requirement)
    for row in rows:
        finish(row)
    focus = one_per_source_row(focus)
    done = []
    for item in items:
        if not item['required']:
            done.append(assess_other(item, rows))
        elif 'step' in item:
            done.append(assess_step(item, focus, requirement))
        else:
            done.append(assess_item(item, focus, name, wanted))
    planned = run.plan_reviews(done, wanted, bool(name))
    preflight = model_analysis.inspect(requirement, done, planned, run.safe_requirement, name)
    review = run.review(planned, preflight)
    if review:
        review['full'] = run.full
    disagreements = apply_review(done, review) if review else 0
    for item in done:
        for cohort in item['cohorts']:
            if item['category'] == '供货' and cohort['name'].startswith('工程项目供货') and cohort.get('samples'):
                cohort['tier_reason'] = tier_condition(cohort)
    cost = calculate(done)
    bundled = bundled_check(focus, name, done) if name else None
    used = {}
    for item in done:
        for row in [s for c in item['cohorts'] for s in c['rows']] + item['references'] + item.get('excluded', []):
            used[row['key']] = row
    sources = Counter((row['project_folder'], row['path'], row['sha'], row['sheet']) for row in used.values())
    files = {}
    for (folder, path, sha, sheet), count in sources.items():
        entry = files.setdefault(sha, {'project': folder, 'path': path, 'sha': sha, 'sheets': [], 'records': 0})
        entry['records'] += count
        if sheet and sheet not in entry['sheets']:
            entry['sheets'].append(sheet)
    asked = model_analysis.unit_questions(requirement) + questions(done, wanted, name)
    if plan:
        asked += [text for text in plan['conditions'] if text not in asked]
    narrative = run.narrate(done, cost, asked, plan['summary'] if plan else '')
    return {'schema': SCHEMA, 'engine': ENGINE_VERSION, 'adoption': adoption(done), 'cost_basis': cost_basis(cost, done), 'fixture': name, 'wanted': wanted, 'work_items': done, 'cost': cost, 'sensitivity': reference_sensitivity(done),
            'bundled': bundled, 'preflight': preflight, 'questions': asked, 'risks': risks(done, cost), 'narrative': narrative, 'plan_summary': plan['summary'] if plan else '',
            'model_run': {**run.finish(), 'disagreements': disagreements},
            'conclusions': conclusions(requirement, done, cost, bundled), 'sources': sorted(files.values(), key=lambda f: -f['records']),
            'corpus_count': len(rows), 'reviewed_count': len(focus),
            'evidence': [{'kind': row['kind'], 'item_id': row['item_id'], 'fingerprint': row['fingerprint']} for row in used.values()],
            'method': {'threshold': f'有效样本不少于{MIN_SAMPLES}个且独立来源不少于{MIN_SOURCES}个才形成区间和中位数',
                       'model': ('大模型看到完整价格资料，负责拆解、可比性判断、建议取价和撰写；数据库提供价格，程序完成计算与核对' if run.full else '大模型负责拆解、分类和撰写，数据库提供价格，程序完成计算') if run.record['calls'] else '本地规则与原表回读，未使用大语言模型'}}

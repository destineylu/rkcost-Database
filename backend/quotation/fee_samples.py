"""Read fee composition (分部分项 / 措施 / 其他项目 / 规费 / 税金) from real quotation summary sheets.

Only cost summary tables are read (工程项目投标报价汇总表, 费用汇总表, 报价单 subtotal blocks). A sheet becomes a
sample only when its parts add up to its stated total, so every rate derived later is backed by a table that is
arithmetically consistent and can be opened at the recorded file, sheet and row. Nothing is inferred when a figure
is missing: the field stays empty. Source files are opened read-only and never modified.
"""
import hashlib
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import PureWindowsPath

EXTRACTOR_VERSION = 'FEE_SUMMARY_V1'
MAX_ROWS, MAX_COLS = 90, 40

# Project category from the project name. Trade words outweigh generic fit-out words ("卫生间增加插座工程" is electrical,
# "卫生间改造消防工程" is fire protection), and the trade named last, right before "工程", decides ties.
CATEGORIES = [
    ('demolition', '拆除剔凿', ('拆除', '剔凿', '清运', '撤租')),
    ('hvac', '通风空调', ('空调', '通风', 'VAV', '风机盘管', '盘管', '冷却塔', '暖通', '新风', '冷冻', '冷却水', '空调机房',
                         '排风', '风机', '风管', '排油烟', '地暖', '热站')),
    ('electrical', '电气照明', ('电气', '照明', '配电', '灯', '弱电', '电缆', '插座', '监控', '控制箱', '充电')),
    # Plain "管道" names no system: "空调腐蚀管道" is air conditioning, "喷淋管道" fire protection.
    ('plumbing', '给排水消防', ('喷淋', '消防', '给排水', '排水', '给水', '水泵', '燃气', '水箱', '热水', '雨水',
                              '消火栓', '污水', '管线', '防腐')),
    ('decoration', '装饰装修', ('装修', '装饰', '恢复', '茶水间', '卫生间', '吊顶', '地面', '石材', '幕墙', '防水', '景观',
                              '涂料', '地毯', '保温', '走道', '租区', '维修', '改造', '翻新', '绿植')),
]
TRADE_WEIGHT = {'demolition': 3, 'hvac': 3, 'electrical': 3, 'plumbing': 3, 'decoration': 1}
CATEGORY_LABELS = {key: label for key, label, _ in CATEGORIES} | {'mixed': '综合', 'other': '其他'}
SCALE_BANDS = [(Decimal('50000'), 'S', '5万元以下'), (Decimal('200000'), 'M', '5万–20万元'),
               (Decimal('1000000'), 'L', '20万–100万元'), (None, 'XL', '100万元以上')]
STAGES = [('结算', 'settlement', '结算'), ('审核', 'audit', '审核'), ('审定', 'audit', '审核'), ('送审', 'audit', '审核'),
          ('控制价', 'control', '招标控制价'), ('招标', 'control', '招标文件'), ('投标', 'bid', '投标报价'),
          ('合同', 'contract', '合同'), ('报价', 'quotation', '报价单')]
STAGE_LABELS = {code: label for _, code, label in STAGES} | {'unknown': '未注明'}
STAGE_PRIORITY = {'contract': 0, 'settlement': 1, 'bid': 2, 'quotation': 3, 'control': 4, 'audit': 5, 'unknown': 6}
TAX_METHODS = [('general', Decimal('0.09'), '一般计税 9%'), ('simplified', Decimal('0.03'), '简易计税 3%'),
               ('small_reduced', Decimal('0.01'), '小规模减按 1%'), ('modern_service', Decimal('0.06'), '6%'),
               ('legacy_10', Decimal('0.10'), '10%（2019年4月前税率）'), ('legacy_11', Decimal('0.11'), '11%（2018年5月前税率）')]
TAX_LABELS = {code: label for code, _, label in TAX_METHODS} | {'none': '未计税', 'unclassified': '无法对应法定税率'}
CENT = Decimal('0.01')


def clean(value):
    return re.sub(r'\s+', '', str(value)) if value not in (None, '') else ''


def amount(value):
    """A money cell as Decimal, or None for blanks, '/' and text."""
    if isinstance(value, bool) or value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        return Decimal(repr(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    text = clean(value).replace(',', '').replace('，', '')
    if re.fullmatch(r'-?\d+(\.\d+)?', text):
        try:
            return Decimal(text).quantize(CENT, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return None
    return None


def top_level(seq):
    """'1', '4', '一', '五' are summary lines; '1.1', '2.2' are breakdowns of them."""
    seq = clean(seq).rstrip('、.')
    return bool(re.fullmatch(r'\d{1,2}|[一二三四五六七八九十]{1,2}', seq)) if seq else True


def find_header(rows):
    for index, row in enumerate(rows[:12]):
        texts = [clean(v) for v in row]
        name_col = next((i for i, t in enumerate(texts) if t in ('项目名称', '项目内容', '汇总内容', '项目描述', '费用名称', '名称')), None)
        if name_col is None:
            continue
        amount_col = next((i for i, t in enumerate(texts) if i > name_col and t.startswith('金额')), None)
        simple = any(t in ('单价', '数量', '除税单价（元）', '合价（元）') or t.startswith('合价') for t in texts)
        if amount_col is None and not simple:
            # Header spread over two rows (e.g. "金额 / 数量 | 除税单价 | 合价").
            following = [clean(v) for v in rows[index + 1]] if index + 1 < len(rows) else []
            simple = any(t.startswith('合价') or t.startswith('除税单价') for t in following)
            amount_col = next((i for i, t in enumerate(texts) if t.startswith('金额')), None)
        if amount_col is not None or simple:
            return index, name_col, amount_col, simple
    return None


def classify_tax(rate):
    if rate is None:
        return 'unclassified'
    if rate == 0:
        return 'none'
    for code, legal, _ in TAX_METHODS:
        if abs(rate - legal) <= Decimal('0.0015'):
            return code
    return 'unclassified'


def stated_rate(name, numbers):
    match = re.search(r'(\d+(?:\.\d+)?)\s*%', name or '')
    if match:
        return Decimal(match.group(1)) / 100
    for value in numbers:
        if Decimal('0') < value < Decimal('0.2'):
            return value
    return None


def extract_summary(rows):
    """Fee composition from one sheet's rows, or None when the sheet is not a balanced cost summary."""
    rows = [list(r)[:MAX_COLS] for r in rows[:MAX_ROWS]]
    header = find_header(rows)
    if not header:
        return None
    head, name_col, amount_col, simple = header
    found, cells, fees_rows, parts = {}, {}, [], []
    tax_rate_in_row = None
    for index in range(head + 1, len(rows)):
        row = rows[index]
        texts = [clean(v) for v in row]
        name = texts[name_col] if name_col < len(texts) else ''
        seq = texts[name_col - 1] if name_col > 0 else ''
        if not name:
            name = next((t for t in texts if t and not re.fullmatch(r'[\d.、一二三四五六七八九十]+', t)), '')
        if not name:
            continue
        value = amount(row[amount_col]) if amount_col is not None and amount_col < len(row) else None
        numbers = [amount(v) for v in row]
        numbers = [n for n in numbers if n is not None]
        raw_numbers = [Decimal(repr(v)) for v in row if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if value is None and simple:
            candidates = [n for n in numbers if n >= 1 or n == 0]
            value = candidates[-1] if candidates else None
        if value is None:
            continue
        where = {'row': index + 1, 'label': name[:60]}
        plain = re.sub(r'^其中[:：]', '', name)
        if plain.startswith('分部分项') and top_level(seq) and '其中' not in name:
            parts.append((value, where))
        elif plain.startswith('措施') and top_level(seq) and not name.startswith('其中'):
            found.setdefault('measures', value); cells.setdefault('measures', where)
        elif '安全文明施工' in plain or '安全生产标准化' in plain:
            found.setdefault('safety', value); cells.setdefault('safety', where)
        elif '单价措施' in plain:
            found.setdefault('unit_measures', value); cells.setdefault('unit_measures', where)
        elif '垃圾场外运输' in plain or '垃圾场内运输' in plain:
            found.setdefault('waste', value); cells.setdefault('waste', where)
        elif plain.startswith('其他项目') and top_level(seq):
            found.setdefault('other', value); cells.setdefault('other', where)
        elif '暂列金额' in plain:
            found.setdefault('provisional', value); cells.setdefault('provisional', where)
        elif '专业工程暂估价' in plain:
            found.setdefault('professional_estimate', value); cells.setdefault('professional_estimate', where)
        elif plain.startswith('规费') and top_level(seq) and not name.startswith('其中'):
            fees_rows.append((value, where))
        elif (plain.startswith('税金') or plain.startswith('增值税') or plain.startswith('销项税')) and top_level(seq):
            found.setdefault('tax', value); cells.setdefault('tax', where)
            tax_rate_in_row = stated_rate(name, raw_numbers)
        elif ('管理费' in plain or '利润' in plain) and top_level(seq) and simple:
            found.setdefault('management_profit', value); cells.setdefault('management_profit', where)
        elif (('合计' in plain and ('=' in plain or '报价' in plain or '费用' in plain or plain in ('合计', '合计（5+6）') or '+' in plain))
              or plain.startswith('工程造价') or plain.startswith('总价') or plain.startswith('投标总价')):
            found['total'] = value; cells['total'] = where      # last total row wins
    if parts:
        found['part'] = sum((v for v, _ in parts), Decimal('0'))
        cells['part'] = parts[0][1] if len(parts) == 1 else {'row': parts[0][1]['row'], 'label': f'{len(parts)}个分部分项合计'}
    if fees_rows:
        found['fees'] = fees_rows[0][0]; cells['fees'] = fees_rows[0][1]
    if not found.get('part') or found.get('total') is None or 'tax' not in found:
        return None
    found.setdefault('measures', Decimal('0'))
    if found['part'] <= 0 or found['total'] <= 0:
        return None
    pre_tax = found['part'] + found['measures'] + found.get('other', Decimal('0')) + found.get('fees', Decimal('0')) \
        + found.get('management_profit', Decimal('0'))
    difference = found['total'] - (pre_tax + found['tax'])
    tolerance = max(Decimal('1.00'), found['total'] * Decimal('0.001'))
    if abs(difference) > tolerance:
        return None
    if found.get('safety') is not None and found['safety'] > found['measures'] + tolerance:
        found.pop('safety'); cells.pop('safety', None)      # a breakdown larger than its total is not trusted
    taxable = pre_tax - found.get('professional_estimate', Decimal('0'))
    implied = (found['tax'] / taxable).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP) if taxable > 0 else None
    return {'amounts': {k: str(v) for k, v in found.items()}, 'cells': cells, 'header_row': head + 1,
            'difference': str(difference), 'implied_tax_rate': str(implied) if implied is not None else '',
            'tax_method': classify_tax(implied), 'stated_tax_rate': str(tax_rate_in_row) if tax_rate_in_row else '',
            'format': 'legacy_fees' if 'fees' in found else ('simple' if simple else 'standard')}


def tax_table(rows):
    """'税金项目计价表': the stated base and rate, e.g. 分部分项工程+措施项目+其他项目 × 9%."""
    for row in rows[:20]:
        texts = [clean(v) for v in row]
        if texts and any(t in ('税金', '增值税') for t in texts):
            numbers = [Decimal(repr(v)) for v in row if isinstance(v, (int, float)) and not isinstance(v, bool)]
            base = next((t for t in texts if '+' in t or '分部分项' in t), '')
            # Percent form (9, 3, 1); the base amount and the tax amount are far larger.
            rate = next((n for n in numbers if Decimal('0') < n <= Decimal('20')), None)
            if base and rate is not None:
                return {'base': base[:80], 'rate_percent': str(rate.normalize())}
    return None


def category_of(text):
    text = text or ''
    # "…卫生间装修改造消防工程": the trade named right before the closing 工程 is the job.
    for chunk in re.split(r'\s+', text):
        title = re.sub(r'[（(][^）)]*[）)]$', '', chunk).strip()
        ending = re.search(r'(.{0,8})工程(合同|报价|清单)?$', title)
        if ending:
            tail = ending.group(1)
            for key, _, words in CATEGORIES:
                if key != 'decoration' and any(tail.endswith(w) or tail.endswith(w + '改造') or tail.endswith(w + '更换') for w in words):
                    return key
    scores, last = {}, {}
    for key, _, words in CATEGORIES:
        hits = [(text.rfind(word), word) for word in words if word in text]
        scores[key] = sum(text.count(word) for _, word in hits) * TRADE_WEIGHT[key]
        last[key] = max((pos for pos, _ in hits), default=-1)
    best = max(scores.values())
    if best == 0:
        return 'other'
    winners = [key for key in scores if scores[key] == best]
    return max(winners, key=lambda key: last[key])


def scale_band(value):
    for limit, code, _ in SCALE_BANDS:
        if limit is None or value < limit:
            return code
    return 'XL'


SCALE_LABELS = {code: label for _, code, label in SCALE_BANDS}


def stage_of(path):
    text = str(path)
    for word, code, _ in STAGES:
        if word in text:
            return code
    return 'unknown'


def year_of(path):
    text = str(path)
    match = re.search(r'RK-F-[A-Z]+-(20\d\d)-', text) or re.search(r'(20[12]\d)年', text) or re.search(r'[（(](20[12]\d)[)）.]', text)
    return int(match.group(1)) if match else None


GENERIC = re.compile(r'^(附件|第[一二三四五六七八九十]+部分|合同|报价|预算|清单|原合同|结算|投标|招标|正式|样板|安装|一次|二次|\d+\s*[、.]?\s*(合同|附件)|'
                     r'[0-9]{2}\s|副本|评标|预算审核|报价清单|合同清单|合同预算|合同文件|增项报价单)')


def project_name(rows, path):
    for row in rows[:6]:
        for value in row:
            text = clean(value)
            match = re.search(r'工程名称[:：](.+?)(?:第\d+页|$)', text)
            if match and match.group(1):
                return match.group(1)[:120]
    parts = PureWindowsPath(str(path)).parts
    for name in [PureWindowsPath(str(path)).stem] + list(reversed(parts[:-1])):
        if not GENERIC.search(name):
            return re.sub(r'^(RK-F-[A-Z]+-\d{4}-\d+(-\d+)?|\d{3})\s*', '', name).strip()[:120] or name[:120]
    return PureWindowsPath(str(path)).stem[:120]


def sheet_rows(path):
    """(sheet name, rows) for every sheet, read-only."""
    suffix = PureWindowsPath(str(path)).suffix.lower()
    if suffix == '.xls':
        import xlrd
        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            for sheet in book.sheets():
                yield sheet.name, [[sheet.cell_value(r, c) for c in range(min(sheet.ncols, MAX_COLS))]
                                   for r in range(min(sheet.nrows, MAX_ROWS))]
        finally:
            book.release_resources()
    else:
        import openpyxl
        book = openpyxl.load_workbook(str(path), read_only=True, data_only=True, keep_links=False)
        try:
            for sheet in book.worksheets:
                yield sheet.title, [list(r) for r in sheet.iter_rows(values_only=True, max_row=MAX_ROWS, max_col=MAX_COLS)]
        finally:
            book.close()


def scan_file(path, relative):
    """All balanced fee summaries in one workbook (usually one), with the file's stated tax table if any."""
    data = open(path, 'rb').read()
    sha = hashlib.sha256(data).hexdigest()
    found, stated = [], None
    for name, rows in sheet_rows(path):
        if '对比' in name or '审核对比' in name:
            continue        # 送审/审定 side-by-side tables: two amounts per line, ambiguous
        if '税金' in name and ('计价' in name or '项目' in name):
            stated = stated or tax_table(rows)
            continue
        summary = extract_summary(rows)
        if summary:
            title = project_name(rows, relative)
            summary.update(sheet=str(name)[:120], project=title, sha256=sha)
            found.append(summary)
    # A workbook often repeats its project summary (工程项目 and 单项/单位工程 sheets): keep distinct figures only.
    unique, seen = [], set()
    for item in found:
        key = (item['amounts']['part'], item['amounts']['total'])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    for item in unique:
        item['stated_tax'] = stated
    return unique


def content_key(amounts):
    return '|'.join(amounts.get(k, '') for k in ('part', 'measures', 'tax', 'total'))

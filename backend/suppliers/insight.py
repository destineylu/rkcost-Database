"""供应商智能问答 (SUPPLIER-INSIGHT-1): a question in plain Chinese -> numbers, a chart, a table and the source rows.

The program reads the question (supplier, years, business line, what is asked), runs the cockpit aggregation in the
asker's scope and writes the answer from those numbers only. Nothing is estimated: when the data does not answer the
question the reply says what is missing. The same function backs the assistant tool supplier_insight, where the
model may explain the result but the numbers come from here.
"""
import re
from datetime import date
from urllib.parse import quote
from decimal import Decimal

from . import cockpit, geo, history

STOP = re.compile(r'供应商|单位|公司|合作|历史|情况|分析|对比|比较|比价|价格|单价|报价|多少|哪些|哪家|哪个|是否|有没有|请|帮我|帮忙|看看|看下|一下|查询|查一下|查|列出|显示|给我|'
                  r'各家|各个|各|所有|全部|的|了|吗|呢|和|与|及|在|是|有|最|贵|便宜|高|低|差异|差距|区别|多|年度|每年|近|年|份|元|万元|什么|怎么样|如何|统计|金额|合同|项目|'
                  r'集中度|风险|异常|分布|趋势|排名|排行|前|[0-9０-９]+|[，。？?！!、,.\s：:（）()]')
INTENTS = [
    ('price', re.compile(r'价格|单价|报价|比价|贵|便宜|价差')),
    ('concentration', re.compile(r'集中|依赖|占比|份额|HHI|垄断|独家')),
    ('risk', re.compile(r'风险|异常|预警|问题|关注|提示|隐患')),
    ('geo', re.compile(r'地区|分布在|哪里|省|城市|区域|地图|所在地|地域|哪个区')),
    ('trend', re.compile(r'趋势|每年|逐年|年度变化|增长|下降|变化')),
    ('ranking', re.compile(r'排名|排行|前\s*\d+|前[一二三四五六七八九十]+|top|TOP|最多|最大|最高|主要供应商|哪些供应商')),
    ('line', re.compile(r'业务线|业务结构|板块|类别|参与.*项目|哪些项目|项目分布')),
]
CN_NUM = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}
SUFFIX = re.compile(r'(股份有限公司|有限责任公司|有限公司|集团|分公司|公司)$')
REGION = re.compile(r'^(北京|上海|天津|重庆|广州|深圳|珠海|厦门|杭州|南京|苏州|河北|江苏|浙江|福建|广东|山东)(市|省)?')


def span_text(first, last):
    if not first:
        return '年份未注明'
    return f'{first} 年' if first == last else f'{first}–{last} 年'


def buildings_text(buildings):
    named = [b['name'] for b in buildings if b['name'] != '未注明']
    return ('涉及 ' + '、'.join(named) + '，') if named else ''


def money_text(value):
    value = Decimal(value or 0)
    if value >= 100000000:
        return f'¥{value / 100000000:.2f} 亿'
    if value >= 10000:
        return f'¥{value / 10000:,.1f} 万'
    return f'¥{value:,.2f}'


def years_of(q):
    today = date.today().year
    found = [int(y) for y in re.findall(r'(20\d\d)', q)]
    near = re.search(r'近\s*([0-9一二两三四五六七八九十]+)\s*年', q)
    if near:
        n = int(near[1]) if near[1].isdigit() else CN_NUM.get(near[1], 3)
        return today - n + 1, today
    if '今年' in q:
        return today, today
    if '去年' in q:
        return today - 1, today - 1
    if len(found) >= 2:
        return min(found), max(found)
    if found:
        return found[0], found[0]
    return None, None


def keys_of(name):
    clean = history.clean_name(name)
    full = history.alias_key(clean)
    core = SUFFIX.sub('', history.alias_key(re.sub(r'（[^）]*）', '', clean)))
    bare = REGION.sub('', core)
    keys = {full, core, bare}
    return {k for k in keys if len(k) >= 3}, bare[:3] if len(bare) >= 3 else ''


def match_supplier(scope, q):
    text = history.alias_key(history.clean_name(q))
    suppliers = {r.supplier_id: r.supplier for r in scope.rows}
    best, best_len = None, 0
    prefixes = {}
    for s in suppliers.values():
        keys, prefix = keys_of(s.name)
        for k in keys:
            if k in text and len(k) > best_len:
                best, best_len = s, len(k)
        if prefix:
            prefixes.setdefault(prefix, []).append(s)
    if best:
        return best
    for prefix, items in prefixes.items():
        if len(items) == 1 and prefix in text:
            return items[0]
    return None


def match_line(scope, q):
    lines = {cockpit.line_of(r) for r in scope.rows}
    hits = [l for l in lines if l in q or (len(l) >= 4 and re.sub(r'(中心|改造|合同)$', '', l) in q)]
    return max(hits, key=len) if hits else ''


def without_supplier(q, supplier):
    text = q
    if supplier:
        for k in sorted(keys_of(supplier.name)[0], key=len, reverse=True):
            text = text.replace(k, ' ')
        text = text.replace(supplier.name, ' ')
        prefix = keys_of(supplier.name)[1]
        if prefix:
            # “北京甲机电…”: the short form may be written with its city in front; neither is a place in the question.
            text = re.sub('(?:' + REGION.pattern.lstrip('^') + ')?' + re.escape(prefix), ' ', text)
    return text


def match_place(q, supplier=None):
    """(province, district) named in the question: a province in full or short form (江苏省/江苏), or a Beijing district
    (海淀区/海淀) — the only district level the map has. A matched supplier's own name never counts as a place."""
    text = without_supplier(q, supplier)
    best, best_len = ('', ''), 0
    for code, row in geo.divisions().items():
        if row['level'] == 'province':
            forms, found = (row['name'], geo.short(row['name'])), (row['name'], '')
        elif code.startswith('1101') and row['level'] == 'district':
            forms, found = (row['name'], row['name'][:-1]), ('北京市', row['name'])
        else:
            continue
        for form in forms:
            if len(form) >= 2 and form in text and len(form) > best_len:
                best, best_len = found, len(form)
    return best


def term_of(q, supplier, line):
    text = without_supplier(q, supplier)
    province, district = match_place(q, supplier)
    for name in (district, district[:-1] if district else '', province, geo.short(province) if province else ''):
        if name:
            text = text.replace(name, ' ')
    if line:
        text = text.replace(line, ' ')
    text = re.sub(r'20\d\d', ' ', text)
    parts = [p for p in STOP.split(text) if len(p) >= 2]
    return max(parts, key=len) if parts else ''


def top_n(q, default=10):
    m = re.search(r'前\s*(\d+)|top\s*(\d+)', q, re.I)
    if m:
        return max(1, min(30, int(m[1] or m[2])))
    m = re.search(r'前([一二三四五六七八九十])', q)
    return CN_NUM.get(m[1], default) if m else default


def answer(actor, question, *, scope=None, action='preview'):
    scope = scope or cockpit.Scope(actor, action)
    q = re.sub(r'\s+', ' ', question).strip()[:300]
    year_from, year_to = years_of(q)
    supplier = match_supplier(scope, q)
    line = match_line(scope, q)
    province, district = match_place(q, supplier)
    intent = next((name for name, rx in INTENTS if rx.search(q)), 'supplier' if supplier else 'overview')
    if (province or district) and intent in ('geo', 'overview'):
        intent = 'place'          # “江苏省的供应商有哪些”: that place's suppliers, not the national distribution
    params = {'year_from': year_from or '', 'year_to': year_to or '', 'line': line, 'province': province, 'district': district}
    span = (f'{year_from}–{year_to} 年' if year_from != year_to else f'{year_from} 年') if year_from else '全部年份'
    scope_text = '、'.join(x for x in (span, district or province, line, supplier.name if supplier else '') if x)
    out = {'question': q, 'intent': intent, 'scope': scope_text, 'filters': {**params, 'supplier': str(supplier.pk) if supplier else ''},
           'chart': None, 'table': None, 'evidence': [], 'program': '程序按当前账号可见数据计算，数值可追溯到合同与报价原件。',
           'assistant_url': '/assistant/?q=' + quote(q)}
    handler = HANDLERS.get(intent, overview)
    return handler(actor, scope, q, params, supplier, line, out)


def overview(actor, scope, q, params, supplier, line, out):
    data = cockpit.build(actor, params, scope=scope)
    k = data['kpis']
    out.update(title='供应商合作概况', text=(
        f"{out['scope']}：{k['suppliers']} 家供应商、{k['contracts']} 份历史合同（其中供应商归属人工确认 {k['contracts_confirmed']} 份），"
        f"分布在 {k['lines']} 条业务线（资料识别的楼栋：" + '、'.join(f"{b['name']} {b['contracts']} 份" for b in k['buildings']) + "）。"
        f"合同文本金额合计 {money_text(k['extracted_amount'])}（{k['extracted_n']} 份可读出金额，"
        f"{k['amount_missing_n']} 份缺失或待核，未核实）；正式台账金额 {money_text(k['verified_amount'])}（{k['verified_n']} 份已核实合同）。"),
        chart={'type': 'trend', 'data': data['trend']},
        suggestions=['合作金额前10的供应商', '供应商集中度如何', '有哪些风险提示', '供应商分布在哪些地区'])
    return out


def ranking(actor, scope, q, params, supplier, line, out):
    data = cockpit.build(actor, params, scope=scope)
    n = top_n(q)
    by_count = bool(re.search(r'份数|数量|次数|最多', q)) and not re.search(r'金额', q)
    rows = sorted(data['ranking'], key=lambda r: (-r['contracts'], -Decimal(r['extracted']))) if by_count else data['ranking']
    rows = rows[:n]
    basis = '历史合同份数' if by_count else '合同文本金额（未核实）'
    out.update(title=f'合作供应商前 {len(rows)} 名（按{basis}）', text=(
        f"{out['scope']}，按{basis}排序，第一名是 {rows[0]['name']}（{rows[0]['contracts']} 份合同，{money_text(rows[0]['extracted'])}）。"
        if rows else '当前范围内没有可统计的合同。'),
        chart={'type': 'bar', 'labels': [r['name'] for r in rows], 'values': [r['contracts'] if by_count else float(r['extracted']) for r in rows],
               'unit': '份' if by_count else '元', 'ids': [r['id'] for r in rows]},
        table={'columns': ['供应商', '合同份数', '合同文本金额', '正式金额', '楼栋', '所在地', '最近合作'],
               'rows': [[r['name'], r['contracts'], money_text(r['extracted']), money_text(r['verified']), '、'.join(b + '座' for b in r['buildings']) or '—', (r['place'] + ('' if r['place_state'] == 'confirmed' else '（待确认）')) if r['place'] else '无依据', r['last'] or '—'] for r in rows],
               'links': [r['url'] for r in rows], 'ids': [r['id'] for r in rows]})
    return out


def place_answer(actor, scope, q, params, supplier, line, out):
    data = cockpit.build(actor, params, scope=scope)
    k, name = data['kpis'], params['district'] or params['province']
    if not k['suppliers']:
        out.update(title=f'{name}合作供应商', text=f'{name}暂无有地域依据（信用代码、合同地址或档案登记）的合作供应商；无依据的供应商不按名称推断所在地。')
        return out
    out = ranking(actor, scope, q, params, supplier, line, out)
    pending = k['located'] - k['located_confirmed']
    out['title'] = f'{name}合作供应商（{k["suppliers"]} 家）'
    out['text'] = (f"{out['scope']}：{k['suppliers']} 家供应商（所在地已确认 {k['located_confirmed']} 家、原文提取待确认 {pending} 家），"
                   f"{k['contracts']} 份历史合同，合同文本金额 {money_text(k['extracted_amount'])}（未核实），正式金额 {money_text(k['verified_amount'])}。"
                   + ('主要业务线：' + '、'.join(f"{l['name']} {l['contracts']} 份" for l in data['lines'][:3]) + '。' if data['lines'] else ''))
    return out


def concentration(actor, scope, q, params, supplier, line, out):
    data = cockpit.build(actor, params, scope=scope)
    c = data['concentration']
    if not c:
        out.update(title='合作集中度', text='当前范围内没有可读出金额的合同，无法计算集中度。')
        return out
    level = {'high': '高度集中', 'medium': '中度集中', 'low': '较分散'}[c['level']]
    top = data['ranking'][:5]
    total = sum(Decimal(r['extracted']) for r in data['ranking']) or Decimal(1)
    out.update(title='合作集中度', text=(
        f"{out['scope']}：前 1 / 3 / 5 家供应商分别占合同文本金额的 {c['top1']}% / {c['top3']}% / {c['top5']}%，"
        f"HHI 指数 {c['hhi']}（{level}；≥2500 为高度集中），{c['n80']} 家供应商覆盖 80% 金额。依据：{c['basis']}。"),
        chart={'type': 'pie', 'items': [{'name': r['name'], 'value': float(r['extracted'])} for r in top] +
               [{'name': '其他供应商', 'value': float(total - sum(Decimal(r['extracted']) for r in top))}]},
        table={'columns': ['供应商', '合同文本金额', '占比', '合同份数'],
               'rows': [[r['name'], money_text(r['extracted']), f"{Decimal(r['extracted']) / total * 100:.1f}%", r['contracts']] for r in data['ranking'][:10]],
               'links': [r['url'] for r in data['ranking'][:10]], 'ids': [r['id'] for r in data['ranking'][:10]]})
    return out


def risk(actor, scope, q, params, supplier, line, out):
    data = cockpit.build(actor, {**params, 'supplier': str(supplier.pk) if supplier else ''}, scope=scope)
    items = [a for a in data['alerts'] if a['level'] != 'info'] or data['alerts']
    out.update(title='风险与关注事项', text=(
        f"{out['scope']}发现 {len(items)} 项需要关注的情况：" + '；'.join(a['title'] for a in items[:5]) + '。各项均注明计算依据，不是信用或履约评级。')
        if items else '当前范围内未发现集中度、合作突变或报价差异方面的提示。',
        table={'columns': ['级别', '事项', '说明', '依据'], 'rows': [[{'high': '高', 'medium': '中', 'info': '提示'}[a['level']], a['title'], a['detail'], a['basis']] for a in items]},
        alerts=items)
    return out


def geo_answer(actor, scope, q, params, supplier, line, out):
    data = cockpit.build(actor, params, scope=scope)
    g = data['geo']
    cov = g['coverage']
    prov = g['provinces']
    out.update(title='供应商地域分布', text=(
        f"{out['scope']}：{cov['suppliers']} 家供应商中 {cov['located']} 家有地域依据（人工确认或档案 {cov['confirmed']} 家，其余为合同原文提取待确认），"
        f"{cov['unlocated']} 家暂无依据、未上图。" + ('分布最多的是 ' + '、'.join(f"{p['name']} {p['suppliers']} 家" for p in prov[:4]) + '。' if prov else '')
        + ('北京市内以 ' + '、'.join(f"{p['name']} {p['suppliers']} 家" for p in [x for x in g['points'] if x['province'] == '北京市' and x['level'] == 'district'][:4]) + ' 等为主。'
           if any(x['province'] == '北京市' and x['level'] == 'district' for x in g['points']) else '')),
        chart={'type': 'bar', 'labels': [p['name'] for p in prov], 'values': [p['suppliers'] for p in prov], 'unit': '家'},
        table={'columns': ['地区', '供应商', '其中已确认', '合同份数', '合同文本金额'],
               'rows': [[p['name'], p['suppliers'], p['confirmed'], p['contracts'], money_text(p['extracted'])] for p in prov]},
        map_focus=True)
    return out


def trend(actor, scope, q, params, supplier, line, out):
    data = cockpit.build(actor, {**params, 'supplier': str(supplier.pk) if supplier else ''}, scope=scope)
    t = data['trend']
    if not t:
        out.update(title='年度趋势', text='当前范围内没有带年份的合同。')
        return out
    peak = max(t, key=lambda x: Decimal(x['extracted']))
    out.update(title='年度合作趋势', text=(
        f"{t[0]['year']}–{t[-1]['year']} 年{'、' + line if line else ''}{'、' + supplier.name if supplier else ''}共 {sum(x['contracts'] for x in t)} 份带年份的合同；合同文本金额最高的是 {peak['year']} 年（{money_text(peak['extracted'])}，"
        f"{peak['contracts']} 份）。" + (f"{data['kpis']['undated']} 份合同没有年份，未计入趋势。" if data['kpis']['undated'] else '') + ('今年数据截至当前。' if t[-1]['year'] == date.today().year else '')),
        chart={'type': 'trend', 'data': t},
        table={'columns': ['年份', '合同份数', '供应商数', '合同文本金额', '正式金额'],
               'rows': [[x['year'], x['contracts'], x['suppliers'], money_text(x['extracted']), money_text(x['verified'])] for x in t]})
    return out


def line_answer(actor, scope, q, params, supplier, line, out):
    if line and not supplier:
        out = ranking(actor, scope, q, params, supplier, line, out)
        out['title'] = f'{line}：主要供应商'
        return out
    data = cockpit.build(actor, {**params, 'supplier': str(supplier.pk) if supplier else ''}, scope=scope)
    rows = data['lines']
    out.update(title='业务结构', text=(f"{out['scope']}的合同分布在 {len(rows)} 条业务线（档案一级目录）："
                                     + '；'.join(f"{l['name']} {l['contracts']} 份、{l['suppliers']} 家供应商" for l in rows[:6]) + '。'),
               chart={'type': 'pie', 'items': [{'name': l['name'], 'value': l['contracts']} for l in rows]},
               table={'columns': ['业务线', '合同份数', '供应商', '合同文本金额'], 'rows': [[l['name'], l['contracts'], l['suppliers'], money_text(l['extracted'])] for l in rows]})
    return out


def price(actor, scope, q, params, supplier, line, out):
    term = term_of(q, supplier, line)
    filters = cockpit.parse_filters(params)
    places = geo.supplier_places(list({r.supplier_id: r.supplier for r in scope.rows}.values())) if (filters['province'] or filters['district']) else None
    rows = cockpit.apply(scope, filters, places)
    quotes = cockpit.quote_rows(rows)
    comps = cockpit.price_comparisons(quotes, focus=supplier.pk if supplier else None, term=term, limit=12,
                                      min_ratio=None if (term or supplier) else Decimal('2'))
    if not comps:
        hits = [x for x in quotes if x['price'] and (not term or cockpit.term_hit(term, x['item'])) and (not supplier or x['supplier_id'] == supplier.pk)]
        if hits:
            out.update(title=f'“{term or "报价"}”的历史报价', text=(
                f"找到 {len(hits)} 行相关报价，但没有两家以上供应商报过同名同单位的清单项，无法横向比价。下表为原表价格（未审批）。"),
                table={'columns': ['清单项', '单位', '单价', '供应商', '文件', '位置'],
                       'rows': [[x['item'], x['unit'], x['raw'], x['supplier'], x['file'], f"{x['sheet']} 第{x['row']}行"] for x in hits[:20]]},
                evidence=[{'label': f"{x['item']} · {x['supplier']}", 'url': f"/price-candidates/native-excel/row/{x['id']}/" if scope.links else '',
                           'snippet': f"{x['file']} {x['sheet']} 第{x['row']}行：{x['raw']}"} for x in hits[:8]])
        else:
            out.update(title='历史报价', text=f"没有找到“{term}”的供应商报价行。可换个清单名称，例如“冷却水泵”“钢管安装”“控制器”。" if term else '没有可比较的报价。')
        return out
    first = comps[0]
    out.update(title=f"同名清单报价对比{'：' + term if term else ''}", text=(
        f"共 {len(comps)} 项清单有两家以上供应商报价。{first['item']}（{first['unit']}）{first['suppliers']} 家报价，"
        f"中位单价 ¥{first['low']}～¥{first['high']}，相差 {first['ratio']} 倍。价格为合同文件中 Excel 报价的原表数值，未经审批；规格、工作内容不同会造成差异，请打开原表核对。"),
        chart={'type': 'price', 'item': first['item'], 'unit': first['unit'], 'entries': first['entries']},
        table={'columns': ['清单项', '单位', '报价家数', '最低中位价', '最高中位价', '倍数'],
               'rows': [[c['item'], c['unit'], c['suppliers'], '¥' + c['low'], '¥' + c['high'], c['ratio']] for c in comps]},
        comparisons=comps,
        evidence=[{'label': f"{e['supplier']} · {first['item']}", 'url': f"/price-candidates/native-excel/row/{ev['id']}/" if scope.links else '',
                   'snippet': f"{ev['file']} {ev['sheet']} 第{ev['row']}行：单价 {ev['raw']}"} for e in first['entries'] for ev in e['evidence'][:1]])
    return out


def supplier_answer(actor, scope, q, params, supplier, line, out):
    p = cockpit.profile(actor, supplier.pk, scope=scope)
    if not p:
        out.update(title=supplier.name, text='当前账号没有该供应商的可见合同。')
        return out
    m = p['metrics']
    timeline = [t for t in p['timeline'] if (not params['year_from'] or (t['year'] or 0) >= params['year_from']) and (not params['year_to'] or (t['year'] and t['year'] <= params['year_to']))]
    place = p['place']
    out.update(title=f"{supplier.name} 合作历史", text=(
        f"{supplier.name}：{m['contracts']} 份历史合同（{span_text(m['first'], m['last'])}），" + buildings_text(m['buildings']) + "业务线 "
        + '、'.join(l['name'] for l in p['lines'][:3]) + f"。合同文本金额 {money_text(m['extracted'])}（{m['extracted_n']} 份可读出金额，未核实），"
        f"正式台账金额 {money_text(m['verified'])}。" + (f"所在地：{place['province']}{place['district'] or place['city']}（{place['basis']}）。" if place else '暂无地域依据。')
        + (f"关联历史报价 {m['quotes']} 行。" if m['quotes'] else '')),
        chart={'type': 'yearly', 'data': [y for y in p['yearly'] if y['year'] != '未注明']},
        table={'columns': ['年份', '合同', '业务线', '金额', '金额状态'],
               'rows': [[t['year'] or '—', t['title'], t['line'], ('¥' + t['amount']) if t['amount'] else '—', t['amount_state']] for t in timeline[:15]],
               'links': [t['url'] for t in timeline[:15]]},
        evidence=[{'label': t['title'], 'url': t['url'], 'snippet': t['clause']} for t in timeline if t['clause']][:6],
        profile_id=p['id'])
    return out


HANDLERS = {'place': place_answer, 'overview': overview, 'ranking': ranking, 'concentration': concentration, 'risk': risk, 'geo': geo_answer,
            'trend': trend, 'line': line_answer, 'price': price, 'supplier': supplier_answer}


def for_model(result):
    """The compact form given to the assistant model: text, table and links, no chart data."""
    table = result.get('table') or {}
    return {'title': result.get('title'), 'answer': result.get('text'), 'scope': result.get('scope'),
            'columns': table.get('columns'), 'rows': (table.get('rows') or [])[:20], 'links': [l for l in (table.get('links') or []) if l][:20],
            'evidence': result.get('evidence', [])[:8],
            'note': '数值由程序从合同与报价原件计算；“合同文本金额”未经核实，不得与正式金额相加；没有数据的指标如实说明缺失，不得推测。'}

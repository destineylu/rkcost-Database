"""供应商驾驶舱 (SUPPLIER-COCKPIT-1): one read-only aggregation behind the map, metrics, ranking, graph, profile and Q&A.

What is counted, and how it is labelled:

* 历史合同: de-duplicated contracts from the archive whose supplier is attributed ('auto' = traceable link from the
  saved observations, 'confirmed' = a person confirmed the supplier). Excluded and income contracts never count.
* 金额 comes in two kinds that are never added together: 正式金额 (verified ledger contracts with their verified
  supplements, services.effective_contracts) and 合同文本金额 (contract_amounts: a value read from the amount clause of
  the contract text, traceable to file and paragraph, not verified). Contracts without a readable amount are counted
  as 金额缺失, not as zero.
* 地域: geo.supplier_places / geo.site_places — master data or document evidence, candidates labelled as such.
* 报价: Excel price rows whose source file is one of the supplier's contract files (未审批的原表提取).
* No performance score, risk rating or location is ever invented: missing data is reported as missing.

Access: history.visible (supplier-limited accounts see only their own suppliers) and, when document permissions are
on, a non-administrator sees only contracts all of whose registered files allow the action (preview for the page,
ai for the assistant). The verified ledger follows document_business.allowed_contracts the same way.
"""
import re
import statistics
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from django.urls import reverse

from . import geo, history
from .contract_amounts import EXTRACTED

ZERO = Decimal('0')
RULE = 'SUPPLIER-COCKPIT-1'
LINE_UNKNOWN = '未归类'
ATTRIBUTED = ('auto', 'confirmed')


def money(value):
    return str((value or ZERO).quantize(Decimal('0.01')))


def year_of(row):
    if row.amount_year:
        return row.amount_year
    text = str(row.facts.get('signed_date') or '')
    return int(text[:4]) if re.match(r'(19|20)\d\d', text) else None


def buildings_of(row):
    """A/B/C座 of 融科资讯中心 named in the contract's documents (building_candidates of the saved observations)."""
    found = set()
    for c in row.candidates.all():
        for src in c.payload.get('sources', []):
            for text in src.get('building_candidates') or []:
                if '座' in text:
                    found.update(re.findall(r'[ABC]', text))
    return sorted(found)


def line_of(row):
    head = (row.folder or '').split('/')[0].strip()
    return head or LINE_UNKNOWN


def simulated_contract(contract):
    return (history.is_simulated(contract.supplier.name) or history.is_simulated(contract.title)
            or contract.contract_number.upper().startswith('SIMULATION'))


class Scope:
    """The contracts and ledger rows one account may see, for one action (preview or ai)."""

    def __init__(self, actor, action='preview'):
        from backend.workbench import document_access as access
        from .services import effective_contracts, scoped_suppliers, supplier_scope
        self.actor, self.action = actor, action
        self.limited = access.enabled() and not access.is_admin(actor)
        self.links = not self.limited
        visible = history.visible(actor).exclude(state__in=('excluded', 'income'))
        self.unattributed = visible.exclude(state__in=ATTRIBUTED).count() if not self.limited else 0
        rows = list(visible.filter(state__in=ATTRIBUTED, supplier__isnull=False).select_related('supplier', 'contract').prefetch_related('candidates'))
        scope = supplier_scope(actor)
        ledger = effective_contracts({'_supplier_scope': scope} if scope is not None else {})
        if self.limited:
            rows = self._documents_allowed(rows)
            from backend.workbench.document_business import allowed_contracts
            ids = set(allowed_contracts(actor, action).exclude(supplier_contract__isnull=True).values_list('supplier_contract_id', flat=True))
            ledger = [r for r in ledger if r['contract'].pk in ids]
        # Simulation records left by acceptance runs (【模拟】 suppliers, SIMULATION- contracts) are never business data.
        real_rows = [r for r in rows if not history.is_simulated(r.supplier.name)]
        real_ledger = [r for r in ledger if not simulated_contract(r['contract'])]
        self.simulated = (len(rows) - len(real_rows)) + (len(ledger) - len(real_ledger))
        self.rows, self.ledger = real_rows, real_ledger
        self.supplier_total = (sum(1 for s in scoped_suppliers(actor).only('name') if not history.is_simulated(s.name)) if not self.limited
                               else len({r.supplier_id for r in real_rows}))

    def _documents_allowed(self, rows):
        from backend.core.models import SourceOccurrence
        from backend.workbench import document_access as access
        policy = access.Policy(self.actor)
        shas = {s['sha256'] for r in rows for s in r.sources if s.get('sha256')}
        found = defaultdict(list)
        for o in SourceOccurrence.objects.filter(asset__sha256__in=shas).select_related('asset', 'cluster'):
            found[o.asset.sha256].append(o)
        kept = []
        for row in rows:
            ok = None
            for s in row.sources:
                identity = access.canonical_path(s.get('path', ''))
                matched = [o for o in found.get(s.get('sha256'), []) if access.canonical_path(o.original_path) == identity]
                if not matched:
                    # An unknown declared attachment cannot prove full-contract
                    # authorization. Do not disclose its amount or supplier graph.
                    ok = False
                    break
                if not policy.allows(self.action, matched[0]):
                    ok = False
                    break
                ok = True
            if ok:
                kept.append(row)
        return kept


# --- Filters ----------------------------------------------------------------------------------------
def parse_filters(params):
    def year(key):
        value = str(params.get(key) or '').strip()
        return int(value) if re.fullmatch(r'(19|20)\d\d', value) else None
    out = {'year_from': year('year_from'), 'year_to': year('year_to'), 'line': str(params.get('line') or '').strip()[:120],
           'province': str(params.get('province') or '').strip()[:40], 'district': str(params.get('district') or '').strip()[:60],
           'supplier': str(params.get('supplier') or '').strip()[:40], 'basis': 'all' if params.get('basis') == 'all' else 'evidence'}
    return out


def apply(scope, f, places=None):
    rows = scope.rows
    if f.get('year_from'):
        rows = [r for r in rows if (year_of(r) or 0) >= f['year_from']]
    if f.get('year_to'):
        rows = [r for r in rows if year_of(r) and year_of(r) <= f['year_to']]
    if f.get('line'):
        rows = [r for r in rows if line_of(r) == f['line']]
    if f.get('supplier'):
        rows = [r for r in rows if str(r.supplier_id) == f['supplier']]
    if (f.get('province') or f.get('district')) and places is not None:
        def inside(r):
            p = places.get(r.supplier_id)
            return bool(p and (not f.get('province') or p['province'] == f['province']) and (not f.get('district') or p['district'] == f['district']))
        rows = [r for r in rows if inside(r)]
    return rows


def ledger_rows(scope, f, supplier_ids=None):
    out = []
    for r in scope.ledger:
        c = r['contract']
        y = c.signed_date.year if c.signed_date else None
        if f.get('year_from') and (y or 0) < f['year_from']:
            continue
        if f.get('year_to') and (not y or y > f['year_to']):
            continue
        if supplier_ids is not None and c.supplier_id not in supplier_ids:
            continue
        out.append(r)
    return out


# --- Quotes -----------------------------------------------------------------------------------------
def unit_price(raw):
    text = re.sub(r'[,，\s¥￥元]', '', str(raw or ''))
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return value if value > 0 else None


def item_key(name, unit):
    return re.sub(r'[\s（）()【】\[\]、，,。.:：;；\-—_/]', '', str(name or '')).lower()[:80] + '|' + re.sub(r'\s', '', str(unit or '')).lower()


def quote_rows(rows):
    """Price rows of the Excel files that are these contracts' files: [{supplier_id, id, item, spec, unit, price, ...}]."""
    from backend.core.models import NativeExcelPriceCandidate, NativeExcelSource
    owner = {}
    for r in rows:
        for s in r.sources:
            if s.get('sha256'):
                owner.setdefault(s['sha256'], r)
    if not owner:
        return []
    sources = {s.pk: s for s in NativeExcelSource.objects.filter(source_sha256__in=list(owner))}
    out = []
    for p in NativeExcelPriceCandidate.objects.filter(source_id__in=list(sources)).only(
            'id', 'source_id', 'item_name', 'specification', 'unit', 'unit_price_raw', 'worksheet', 'source_row'):
        src = sources[p.source_id]
        row = owner[src.source_sha256]
        out.append({'supplier_id': row.supplier_id, 'supplier': row.supplier.name, 'contract_id': row.pk, 'contract': row.title,
                    'id': str(p.pk), 'source_id': str(src.pk), 'file': src.relative_path.replace('\\', '/').rsplit('/', 1)[-1],
                    'item': p.item_name.strip()[:120], 'spec': (p.specification or '').strip()[:120], 'unit': p.unit.strip()[:20],
                    'price': unit_price(p.unit_price_raw), 'raw': p.unit_price_raw, 'sheet': p.worksheet, 'row': p.source_row,
                    'year': year_of(row), 'key': item_key(p.item_name, p.unit)})
    return out


SUSPECT_RATIO = Decimal('10')


def term_hit(term, text):
    """Every word of the term is in the text, or (for one word) its two-character pieces are: 冷却水泵 ~ 冷却水循环水泵."""
    words = term.split()
    if all(w in text for w in words):
        return True
    if len(words) == 1 and len(term) >= 4:
        return all(term[i:i + 2] in text for i in range(0, len(term) - 1, 2))
    return False


def price_comparisons(quotes, focus=None, limit=30, min_ratio=Decimal('1.5'), term=''):
    """Items+unit quoted by two or more suppliers: each supplier's median unit price and the spread between them."""
    groups = defaultdict(lambda: defaultdict(list))
    for q in quotes:
        if q['price'] is None:
            continue
        if term and not term_hit(term, q['item']):
            continue
        groups[q['key']][q['supplier_id']].append(q)
    out = []
    for key, by_supplier in groups.items():
        if len(by_supplier) < 2 or (focus and focus not in by_supplier):
            continue
        entries = []
        for sid, items in by_supplier.items():
            prices = sorted(i['price'] for i in items)
            entries.append({'supplier_id': str(sid), 'supplier': items[0]['supplier'], 'median': money(Decimal(statistics.median(prices))),
                            'min': money(prices[0]), 'max': money(prices[-1]), 'n': len(prices), 'specs': sorted({i['spec'] for i in items if i['spec']})[:3],
                            'evidence': [{'id': i['id'], 'file': i['file'], 'sheet': i['sheet'], 'row': i['row'], 'raw': i['raw'], 'year': i['year']} for i in items[:3]]})
        medians = [Decimal(e['median']) for e in entries]
        low, high = min(medians), max(medians)
        ratio = (high / low) if low else None
        if ratio is None or (min_ratio and ratio < min_ratio and not term):
            continue
        first = next(iter(by_supplier.values()))[0]
        out.append({'item': first['item'], 'unit': first['unit'], 'suppliers': len(entries), 'ratio': str(ratio.quantize(Decimal('0.01'))),
                    'suspect': ratio > SUSPECT_RATIO,
                    'low': money(low), 'high': money(high), 'entries': sorted(entries, key=lambda e: Decimal(e['median']))})
    out.sort(key=lambda g: (g['suspect'], -Decimal(g['ratio']), -g['suppliers']))
    return out[:limit]


# --- The cockpit ------------------------------------------------------------------------------------
def supplier_url(scope, sid):
    return reverse('workbench:supplier_record', args=[sid]) if scope.links else ''


def original_url(scope, path, sha):
    """The permission-checked preview of a registered original (document library), or '' when the account may not open it."""
    from backend.workbench import document_access as access
    if not path or not sha:
        return ''
    occurrence = access.occurrence_for(path, sha, user=scope.actor, action='preview')
    return reverse('workbench:document_preview', args=[occurrence.pk]) if occurrence else ''


def contract_original(scope, row):
    ev = row.amount_evidence or {}
    if ev.get('path') and ev.get('sha256'):
        return original_url(scope, ev['path'], ev['sha256'])
    for s in row.sources:
        if s.get('extension') in ('.docx', '.doc', '.pdf'):
            url = original_url(scope, s.get('path'), s.get('sha256'))
            if url:
                return url
    return ''


def contract_url(scope, row):
    return reverse('workbench:supplier_history_detail', args=[row.pk]) if scope.links else ''


CONCENTRATION_MIN = 6


def concentration(amounts):
    values = sorted((v for v in amounts.values() if v > 0), reverse=True)
    total = sum(values, ZERO)
    if not total:
        return None
    shares = [v / total for v in values]
    cum, n80 = ZERO, 0
    for s in shares:
        cum += s
        n80 += 1
        if cum >= Decimal('0.8'):
            break
    pct = lambda n: str((sum(shares[:n], ZERO) * 100).quantize(Decimal('0.1')))
    hhi = sum((s * 100) ** 2 for s in shares)
    lorenz, acc = [], ZERO
    for i, s in enumerate(shares[:40], 1):
        acc += s
        lorenz.append({'rank': i, 'cum': str((acc * 100).quantize(Decimal('0.1')))})
    return {'basis': '合同文本金额（可追溯，未核实）', 'suppliers': len(values), 'top1': pct(1), 'top3': pct(3), 'top5': pct(5),
            'hhi': str(Decimal(hhi).quantize(Decimal('1'))), 'n80': n80, 'lorenz': lorenz,
            'level': 'high' if hhi >= 2500 else 'medium' if hhi >= 1500 else 'low'}


def build(actor, params=None, *, scope=None):
    scope = scope or Scope(actor)
    f = parse_filters(params or {})
    suppliers = {r.supplier_id: r.supplier for r in scope.rows}
    places = geo.supplier_places(list(suppliers.values()))
    if f['basis'] == 'evidence':
        pass  # candidates are shown, labelled; 'all' is reserved for future manual-only views
    rows = apply(scope, f, places)
    ids = {r.supplier_id for r in rows}
    ledger = ledger_rows(scope, f, ids if (f['line'] or f['province'] or f['district'] or f['supplier']) else None)
    sites = geo.site_places([r.pk for r in rows])
    by_supplier = defaultdict(list)
    for r in rows:
        by_supplier[r.supplier_id].append(r)
    extracted = {sid: sum((r.extracted_amount or ZERO for r in items if r.amount_state in EXTRACTED), ZERO) for sid, items in by_supplier.items()}
    verified_by = defaultdict(lambda: ZERO)
    for r in ledger:
        verified_by[r['contract'].supplier_id] += r['effective_amount']
    quotes = quote_rows(rows)
    quotes_by = Counter(q['supplier_id'] for q in quotes)

    # metrics
    years = sorted({year_of(r) for r in rows if year_of(r)})
    kpis = {'suppliers': len(by_supplier), 'suppliers_total': scope.supplier_total, 'contracts': len(rows),
            'contracts_confirmed': sum(r.state == 'confirmed' for r in rows), 'contracts_auto': sum(r.state == 'auto' for r in rows),
            'buildings': building_counts(rows), 'lines': len({line_of(r) for r in rows}),
            'extracted_amount': money(sum(extracted.values(), ZERO)), 'extracted_n': sum(r.amount_state in EXTRACTED for r in rows),
            'amount_missing_n': sum(r.amount_state not in EXTRACTED and r.amount_state != 'verified' for r in rows),
            'verified_amount': money(sum((r['effective_amount'] for r in ledger), ZERO)), 'verified_n': len(ledger),
            'quote_rows': len(quotes), 'quote_suppliers': len(quotes_by), 'years': [years[0], years[-1]] if years else [],
            'undated': sum(not year_of(r) for r in rows),
            'located': sum(1 for sid in by_supplier if sid in places), 'located_confirmed': sum(1 for sid in by_supplier if places.get(sid, {}).get('state') == 'confirmed'),
            'sites_located': sum(1 for r in rows if r.pk in sites)}

    trend = defaultdict(lambda: {'contracts': 0, 'extracted': ZERO, 'verified': ZERO, 'suppliers': set()})
    for r in rows:
        y = year_of(r)
        if not y:
            continue
        trend[y]['contracts'] += 1
        trend[y]['suppliers'].add(r.supplier_id)
        if r.amount_state in EXTRACTED:
            trend[y]['extracted'] += r.extracted_amount or ZERO
    for r in ledger:
        if r['contract'].signed_date:
            trend[r['contract'].signed_date.year]['verified'] += r['effective_amount']
    trend_out = [{'year': y, 'contracts': v['contracts'], 'extracted': money(v['extracted']), 'verified': money(v['verified']), 'suppliers': len(v['suppliers'])}
                 for y, v in sorted(trend.items())]

    lines = defaultdict(lambda: {'contracts': 0, 'extracted': ZERO, 'suppliers': set(), 'by': defaultdict(lambda: ZERO), 'count_by': Counter()})
    for r in rows:
        item = lines[line_of(r)]
        item['contracts'] += 1
        item['suppliers'].add(r.supplier_id)
        item['count_by'][r.supplier_id] += 1
        if r.amount_state in EXTRACTED:
            item['extracted'] += r.extracted_amount or ZERO
            item['by'][r.supplier_id] += r.extracted_amount or ZERO
    lines_out = [{'name': k, 'contracts': v['contracts'], 'extracted': money(v['extracted']), 'suppliers': len(v['suppliers'])}
                 for k, v in sorted(lines.items(), key=lambda kv: -kv[1]['contracts'])]

    ranking = []
    for sid, items in by_supplier.items():
        ys = sorted({year_of(r) for r in items if year_of(r)})
        p = places.get(sid)
        ranking.append({'id': str(sid), 'name': suppliers[sid].name, 'contracts': len(items), 'extracted': money(extracted.get(sid)),
                        'verified': money(verified_by.get(sid)), 'buildings': sorted({b for r in items for b in buildings_of(r)}),
                        'lines': sorted({line_of(r) for r in items}), 'first': ys[0] if ys else None, 'last': ys[-1] if ys else None,
                        'quotes': quotes_by.get(sid, 0), 'missing': sum(r.amount_state not in EXTRACTED and r.amount_state != 'verified' for r in items),
                        'place': ' '.join(x for x in (p['province'], p['district'] or p['city']) if x) if p else '',
                        'place_state': p['state'] if p else '', 'url': supplier_url(scope, sid)})
    ranking.sort(key=lambda x: (-Decimal(x['extracted']), -x['contracts'], x['name']))

    conc = concentration(extracted)
    from .models import SupplierEvaluation
    evaluated = set(SupplierEvaluation.objects.filter(state='confirmed', supplier_id__in=list(by_supplier)).values_list('supplier_id', flat=True))
    site_confirmed = sum(1 for r in rows if sites.get(r.pk, {}).get('state') == 'confirmed')
    trust = [
        {'key': 'amount', 'label': '合同金额', 'unit': '份', 'ok': kpis['verified_n'], 'ok_text': '已核实台账合同',
         'cand': kpis['extracted_n'], 'cand_text': '合同正文读取（未核实）', 'miss': kpis['amount_missing_n'], 'miss_text': '缺失或待核'},
        {'key': 'location', 'label': '供应商地域', 'unit': '家', 'ok': kpis['located_confirmed'], 'ok_text': '已确认或档案登记',
         'cand': kpis['located'] - kpis['located_confirmed'], 'cand_text': '信用代码或地址原文提取（待确认）', 'miss': kpis['suppliers'] - kpis['located'], 'miss_text': '无依据，不上图'},
        {'key': 'site', 'label': '项目实施地点', 'unit': '份', 'ok': site_confirmed, 'ok_text': '已确认',
         'cand': kpis['sites_located'] - site_confirmed, 'cand_text': '合同“工程地点”原文（待确认）', 'miss': len(rows) - kpis['sites_located'], 'miss_text': '合同未写明'},
        {'key': 'quotes', 'label': '历史报价', 'unit': '行', 'ok': 0, 'ok_text': '已审批发布', 'cand': kpis['quote_rows'], 'cand_text': '合同文件 Excel 原表提取（未审批）',
         'miss': 0, 'miss_text': ''},
        {'key': 'evaluation', 'label': '履约评价', 'unit': '家', 'ok': len(evaluated), 'ok_text': '有已确认评价', 'cand': 0, 'cand_text': '',
         'miss': len(by_supplier) - len(evaluated), 'miss_text': '无评价，不显示评分'},
    ]
    return {'rule': RULE, 'generated': date.today().isoformat(), 'filters': f, 'limited': scope.limited,
            'options': {'years': years, 'lines': [l['name'] for l in lines_out]},
            'kpis': kpis, 'trust': trust, 'trend': trend_out, 'lines': lines_out, 'ranking': ranking[:60], 'concentration': conc,
            'prices': price_comparisons(quotes, limit=40, min_ratio=Decimal('1.5')),
            'geo': geo_layer(scope, rows, by_supplier, extracted, places, sites, suppliers),
            'alerts': alerts(scope, rows, by_supplier, extracted, lines, quotes, places, conc, trend),
            'graph': graph(scope, rows, by_supplier, extracted, places, f),
            'notes': {'extracted': '合同文本金额：从合同正文金额条款读取，可追溯到文件与段落，未经核实，不与正式金额相加。',
                      'verified': '正式金额：已核实合同台账＋已核实补充协议。',
                      'location': '地域：统一社会信用代码登记机关、合同乙方地址或档案地址；候选为原文提取、待人工确认，绝不按名称推断。',
                      'performance': '履约评分、风险评级：系统中尚无已确认的评价记录时不显示分数。',
                      'simulation': f'验收演练留下的模拟记录（【模拟】供应商、SIMULATION- 合同）不计入任何指标{"（本范围已排除 %d 条）" % scope.simulated if scope.simulated else ""}。'}}


def building_counts(rows):
    out = Counter()
    for r in rows:
        b = buildings_of(r)
        for letter in b:
            out[letter + '座'] += 1
        if not b:
            out['未注明'] += 1
    return [{'name': k, 'contracts': out[k]} for k in ('A座', 'B座', 'C座', '未注明') if out[k]]


def label_of(p):
    return p['district'] or p['city'] or p['province']


def geo_layer(scope, rows, by_supplier, extracted, places, sites, suppliers):
    provinces = defaultdict(lambda: {'suppliers': set(), 'confirmed': set(), 'contracts': 0, 'extracted': ZERO})
    districts = defaultdict(lambda: {'suppliers': set(), 'confirmed': set(), 'contracts': 0, 'extracted': ZERO, 'names': Counter()})
    for sid, items in by_supplier.items():
        p = places.get(sid)
        if not p:
            continue
        amount = extracted.get(sid, ZERO)
        for bucket, key in ((provinces, p['province']), (districts, (p['province'], label_of(p), p['code'], p['level']))):
            b = bucket[key]
            b['suppliers'].add(sid)
            if p['state'] == 'confirmed':
                b['confirmed'].add(sid)
            b['contracts'] += len(items)
            b['extracted'] += amount
        districts[(p['province'], label_of(p), p['code'], p['level'])]['names'][suppliers[sid].name] = len(items)
    table = geo.divisions()
    prov_out = []
    for name, v in provinces.items():
        row = next((r for r in table.values() if r['level'] == 'province' and r['name'] == name), None)
        prov_out.append({'name': name, 'code': str(row['adcode']) if row else '',
                         'suppliers': len(v['suppliers']), 'confirmed': len(v['confirmed']), 'contracts': v['contracts'], 'extracted': money(v['extracted'])})
    points = []
    for (prov, name, code, level), v in districts.items():
        points.append({'province': prov, 'name': name, 'code': code, 'level': level, 'suppliers': len(v['suppliers']),
                       'confirmed': len(v['confirmed']), 'contracts': v['contracts'], 'extracted': money(v['extracted']),
                       'top': [n for n, _ in v['names'].most_common(6)]})
    site_groups = defaultdict(lambda: {'contracts': 0, 'extracted': ZERO, 'confirmed': 0, 'values': Counter()})
    flows = defaultdict(lambda: {'contracts': 0, 'extracted': ZERO, 'suppliers': set()})
    for r in rows:
        s = sites.get(r.pk)
        if not s:
            continue
        g = site_groups[(s['province'], label_of(s), s['code'])]
        g['contracts'] += 1
        g['confirmed'] += s['state'] == 'confirmed'
        g['values'][s['value']] += 1
        amount = r.extracted_amount if r.amount_state in EXTRACTED and r.extracted_amount else ZERO
        g['extracted'] += amount
        p = places.get(r.supplier_id)
        if p and p['code'] != s['code']:
            fl = flows[(p['code'], s['code'])]
            fl['contracts'] += 1
            fl['extracted'] += amount
            fl['suppliers'].add(r.supplier_id)
    site_out = []
    for (prov, name, code), v in site_groups.items():
        site_out.append({'province': prov, 'name': name, 'code': code, 'contracts': v['contracts'], 'confirmed': v['confirmed'],
                         'extracted': money(v['extracted']), 'examples': [n for n, _ in v['values'].most_common(3)]})
    flow_out = []
    for (a, b), v in sorted(flows.items(), key=lambda kv: -kv[1]['contracts'])[:80]:
        pa, pb = geo.place(a), geo.place(b)
        flow_out.append({'from': label_of(pa), 'from_province': pa['province'], 'to': label_of(pb), 'to_province': pb['province'],
                         'contracts': v['contracts'], 'extracted': money(v['extracted']),
                         'suppliers': len(v['suppliers'])})
    total = len(by_supplier)
    located = sum(1 for sid in by_supplier if sid in places)
    return {'provinces': sorted(prov_out, key=lambda x: -x['suppliers']), 'points': sorted(points, key=lambda x: -x['suppliers']),
            'sites': sorted(site_out, key=lambda x: -x['contracts']), 'flows': flow_out,
            'coverage': {'suppliers': total, 'located': located, 'confirmed': sum(1 for sid in by_supplier if places.get(sid, {}).get('state') == 'confirmed'),
                         'unlocated': total - located, 'contracts': len(rows), 'sites': sum(1 for r in rows if r.pk in sites)}}


def alerts(scope, rows, by_supplier, extracted, lines, quotes, places, conc, trend):
    """管理提示 computed from the data; each says its basis and links to the rows behind it."""
    out = []
    names = {r.supplier_id: r.supplier.name for r in rows}
    # Concentration says something only across enough suppliers: three suppliers are trivially '100% in the top five'.
    if conc and conc['level'] != 'low' and conc['suppliers'] >= CONCENTRATION_MIN:
        out.append({'level': 'high' if conc['level'] == 'high' else 'medium', 'kind': 'concentration', 'title': '合作金额集中度偏高',
                    'detail': f"前 5 家供应商占合同文本金额 {conc['top5']}%，HHI {conc['hhi']}；{conc['n80']} 家覆盖 80% 金额。",
                    'basis': conc['basis'], 'action': {'type': 'panel', 'target': 'concentration'}})
    for name, v in sorted(lines.items(), key=lambda kv: -kv[1]['contracts']):
        total = v['extracted']
        if v['contracts'] < 4 or not total or len(v['suppliers']) < 2:
            continue
        sid, top = max(v['by'].items(), key=lambda kv: kv[1])
        share = top / total * 100
        if share >= 60:
            out.append({'level': 'medium', 'kind': 'line_dependency', 'title': f'{name}：单一供应商依赖',
                        'detail': f'{names[sid]} 占该业务线合同文本金额 {share.quantize(Decimal("0.1"))}%（{v["count_by"][sid]}/{v["contracts"]} 份合同）。',
                        'basis': '按档案一级目录（业务线）归集的合同文本金额', 'action': {'type': 'filter', 'line': name, 'supplier': str(sid)}})
    years = sorted(y for y in trend if y)
    if len(years) >= 2:
        current, previous = years[-1], years[-2]
        per = defaultdict(lambda: defaultdict(lambda: [0, ZERO]))
        for r in rows:
            y = year_of(r)
            if y in (current, previous):
                per[r.supplier_id][y][0] += 1
                per[r.supplier_id][y][1] += r.extracted_amount if r.amount_state in EXTRACTED and r.extracted_amount else ZERO
        partial = current == date.today().year
        for sid, ys in per.items():
            a, b = ys[previous], ys[current]
            if a[0] >= 3 and b[0] == 0:
                out.append({'level': 'medium', 'kind': 'change', 'title': f'{names[sid]}：合作中断',
                            'detail': f'{previous} 年 {a[0]} 份合同，{current} 年{"（截至目前）" if partial else ""}无新合同。',
                            'basis': '按合同年份统计的历史合同份数', 'action': {'type': 'supplier', 'id': str(sid)}})
            elif b[1] >= Decimal('500000') and a[1] > 0 and b[1] >= a[1] * 3:
                out.append({'level': 'medium', 'kind': 'change', 'title': f'{names[sid]}：合作金额骤增',
                            'detail': f'{current} 年合同文本金额 ¥{b[1]:,.0f}，为 {previous} 年（¥{a[1]:,.0f}）的 {(b[1] / a[1]).quantize(Decimal("0.1"))} 倍。',
                            'basis': '合同文本金额（未核实）', 'action': {'type': 'supplier', 'id': str(sid)}})
            elif b[1] >= Decimal('1000000') and a[0] == 0 and not any(year_of(r) and year_of(r) < current for r in by_supplier[sid]):
                out.append({'level': 'info', 'kind': 'change', 'title': f'{names[sid]}：新进大额合作',
                            'detail': f'首次合作即在 {current} 年签下合同文本金额 ¥{b[1]:,.0f}。', 'basis': '合同文本金额（未核实）',
                            'action': {'type': 'supplier', 'id': str(sid)}})
    gaps = price_comparisons(quotes, limit=300, min_ratio=Decimal('2'))
    plain = [g for g in gaps if not g['suspect']]
    suspect = [g for g in gaps if g['suspect']]
    if plain:
        top = plain[0]
        out.append({'level': 'medium', 'kind': 'price', 'title': f'{len(plain)} 项同名清单报价相差 2–10 倍',
                    'detail': f"差异最大：{top['item']}（{top['unit']}）{top['suppliers']} 家报价，中位单价 ¥{top['low']}～¥{top['high']}，相差 {top['ratio']} 倍。规格、工作内容不同也会造成差异，需看原表。",
                    'basis': '合同文件中的 Excel 报价行（原表提取，未审批）', 'action': {'type': 'panel', 'target': 'prices'}})
    if suspect:
        out.append({'level': 'info', 'kind': 'price', 'title': f'{len(suspect)} 项同名清单单价相差 10 倍以上',
                    'detail': f"如 {suspect[0]['item']}（{suspect[0]['unit']}）¥{suspect[0]['low']}～¥{suspect[0]['high']}。差距过大通常是规格、计量口径或录入不一致，不作为价格差异判断，请核对原表。",
                    'basis': '合同文件中的 Excel 报价行（原表提取，未审批）', 'action': {'type': 'panel', 'target': 'prices'}})
    missing = sum(r.amount_state not in EXTRACTED and r.amount_state != 'verified' for r in rows)
    if missing:
        out.append({'level': 'info', 'kind': 'data', 'title': f'{missing} 份合同金额缺失或待核',
                    'detail': '扫描件、只有报价表合计或多个不同金额的合同不计入金额统计，需人工核对原件。',
                    'basis': '合同金额归集结果', 'action': {'type': 'link', 'url': reverse('workbench:supplier_history_amounts') if scope.links else ''}})
    if scope.unattributed:
        out.append({'level': 'info', 'kind': 'data', 'title': f'{scope.unattributed} 份历史合同尚未确定供应商',
                    'detail': '待确认、冲突或无法识别供应商的合同不进入驾驶舱统计。', 'basis': '历史合同归集',
                    'action': {'type': 'link', 'url': reverse('workbench:supplier_history') + '?state=pending' if scope.links else ''}})
    conflicts = location_conflicts([s for s in by_supplier])
    pending = sum(1 for sid in by_supplier if places.get(sid, {}).get('state') == 'candidate')
    if pending or conflicts:
        out.append({'level': 'info', 'kind': 'location', 'title': f'{pending} 家供应商地域待确认' + (f'，{len(conflicts)} 家证据不一致' if conflicts else ''),
                    'detail': '地图上的虚线标记为原文提取、尚未人工确认的位置；确认后变为实心。', 'basis': '统一社会信用代码、合同地址',
                    'action': {'type': 'link', 'url': reverse('workbench:supplier_cockpit_locations') if scope.links else ''}})
    if not scope.limited:
        from .models import SupplierEvaluation
        if not SupplierEvaluation.objects.filter(state='confirmed').exists():
            out.append({'level': 'info', 'kind': 'data', 'title': '尚无已确认的履约评价', 'detail': '驾驶舱不显示履约评分或风险评级，录入并确认评价后自动呈现。',
                        'basis': '供应商评价记录', 'action': {'type': 'link', 'url': reverse('workbench:supplier_evaluations')}})
    order = {'high': 0, 'medium': 1, 'info': 2}
    return sorted(out, key=lambda a: order[a['level']])[:14]


def location_conflicts(supplier_ids):
    from .models import LocationEvidence
    provinces = defaultdict(set)
    for sid, prov in LocationEvidence.objects.filter(subject='supplier', supplier_id__in=supplier_ids).exclude(state='rejected').values_list('supplier_id', 'province'):
        provinces[sid].add(prov)
    return {sid for sid, v in provinces.items() if len(v) > 1}


def graph(scope, rows, by_supplier, extracted, places, f, limit=28):
    """Relationship graph: business lines, suppliers, places; a focused supplier adds its contracts and partners."""
    nodes, links, seen = [], [], set()

    def node(nid, name, cat, value=0, **extra):
        if nid not in seen:
            seen.add(nid)
            nodes.append({'id': nid, 'name': name, 'category': cat, 'value': value, **extra})
    focus = f.get('supplier')
    top = sorted(by_supplier, key=lambda s: (-(extracted.get(s) or ZERO), -len(by_supplier[s])))[:limit]
    if focus:
        top = [s for s in by_supplier if str(s) == focus] or top
    for sid in top:
        items = by_supplier[sid]
        node('s:' + str(sid), items[0].supplier.name, 0, float(extracted.get(sid) or 0), contracts=len(items), sid=str(sid), url=supplier_url(scope, sid))
        for line, n in Counter(line_of(r) for r in items).items():
            node('l:' + line, line, 1, n, line=line)
            links.append({'source': 's:' + str(sid), 'target': 'l:' + line, 'value': n, 'label': f'{n} 份合同'})
        p = places.get(sid)
        if p:
            pid = 'p:' + p['code']
            node(pid, label_of(p), 2, 1, place=p['province'], district=p['district'])
            links.append({'source': 's:' + str(sid), 'target': pid, 'value': 1, 'label': p['basis'], 'dashed': p['state'] != 'confirmed'})
    if focus and top:
        sid = top[0]
        projects = defaultdict(list)
        for r in by_supplier[sid][:40]:
            cid = 'c:' + str(r.pk)
            amount = float(r.extracted_amount) if r.amount_state in EXTRACTED and r.extracted_amount else 0
            node(cid, (r.code + ' ' if r.code else '') + r.title[:24], 3, amount, url=contract_url(scope, r), year=year_of(r))
            links.append({'source': 's:' + str(sid), 'target': cid, 'value': 1})
            projects[history.project_label(r)].append(r)
        partners = Counter()
        labels = set(projects)
        for r in rows:
            if r.supplier_id != sid and history.project_label(r) in labels:
                partners[(r.supplier_id, history.project_label(r))] += 1
        for (pid, label), n in list(partners.items())[:20]:
            other = by_supplier.get(pid)
            if not other:
                continue
            node('s:' + str(pid), other[0].supplier.name, 0, float(extracted.get(pid) or 0), contracts=len(other), sid=str(pid), url=supplier_url(scope, pid))
            for r in projects[label][:1]:
                links.append({'source': 'c:' + str(r.pk), 'target': 's:' + str(pid), 'value': n, 'label': '同项目合作：' + label[:30]})
    return {'nodes': nodes, 'links': links, 'categories': ['供应商', '业务线', '所在地', '合同'], 'focus': focus or ''}


# --- 供应商全景画像 -----------------------------------------------------------------------------------
def profile(actor, supplier_id, *, scope=None):
    from .models import (AnnualRating, LocationEvidence, SupplierEvaluation, SupplierLicense, SupplierProfile, SupplierQualification)
    scope = scope or Scope(actor)
    items = [r for r in scope.rows if str(r.supplier_id) == str(supplier_id)]
    ledger = [r for r in scope.ledger if str(r['contract'].supplier_id) == str(supplier_id)]
    if not items and not ledger:
        return None
    supplier = items[0].supplier if items else ledger[0]['contract'].supplier
    place = geo.supplier_places([supplier]).get(supplier.pk)
    yearly = defaultdict(lambda: {'contracts': 0, 'extracted': ZERO, 'verified': ZERO})
    for r in items:
        y = year_of(r) or 0
        yearly[y]['contracts'] += 1
        if r.amount_state in EXTRACTED:
            yearly[y]['extracted'] += r.extracted_amount or ZERO
    for r in ledger:
        y = r['contract'].signed_date.year if r['contract'].signed_date else 0
        yearly[y]['verified'] += r['effective_amount']
    quotes = quote_rows(items)
    all_quotes = quote_rows(scope.rows) if quotes else []
    comparisons = price_comparisons(all_quotes, focus=supplier.pk, limit=12, min_ratio=None) if quotes else []
    lines = Counter(line_of(r) for r in items)
    ys = sorted({year_of(r) for r in items if year_of(r)})
    extracted = sum((r.extracted_amount or ZERO for r in items if r.amount_state in EXTRACTED), ZERO)
    timeline = []
    for r in sorted(items, key=lambda r: (year_of(r) or 0, str(r.facts.get('signed_date') or ''), r.code), reverse=True):
        timeline.append({'id': str(r.pk), 'title': r.title, 'code': r.code, 'year': year_of(r), 'date': str(r.facts.get('signed_date') or ''),
                         'project': history.project_label(r), 'line': line_of(r), 'buildings': buildings_of(r), 'state': r.get_state_display(),
                         'amount': money(r.extracted_amount) if r.amount_state in EXTRACTED and r.extracted_amount else '',
                         'amount_state': r.get_amount_state_display() if r.amount_state else '金额未归集',
                         'clause': (r.amount_evidence or {}).get('snippet', '')[:140], 'files': len(r.sources), 'url': contract_url(scope, r),
                         'original': contract_original(scope, r) if len(timeline) < 30 else ''})
    tags = []
    if ys:
        tags.append(f'合作 {ys[-1] - ys[0] + 1} 年（{ys[0]}–{ys[-1]}）' if ys[-1] != ys[0] else f'{ys[0]} 年合作')
    if len(lines) > 1:
        tags.append(f'跨 {len(lines)} 条业务线')
    if quotes:
        tags.append(f'{len(quotes)} 行历史报价')
    if ys and ys[-1] >= date.today().year - 1:
        tags.append('近期活跃')
    if place:
        tags.append(('📍 ' if place['state'] == 'confirmed' else '📍 待确认 ') + ' '.join(x for x in (place['province'], place['district']) if x))
    evidence = [{'id': str(e.pk), 'source': e.get_source_display(), 'value': e.value, 'place': ' '.join(x for x in (e.province, e.city, e.district) if x),
                 'state': e.get_state_display(), 'state_key': e.state, 'snippet': e.evidence.get('snippet', '') or e.evidence.get('basis', ''),
                 'file': str(e.evidence.get('path', '')).replace('\\', '/').rsplit('/', 1)[-1], 'locator': e.evidence.get('locator', ''),
                 'original': original_url(scope, e.evidence.get('path'), e.evidence.get('sha256'))}
                for e in LocationEvidence.objects.filter(subject='supplier', supplier=supplier).order_by('state', 'source')[:12]]
    management = None
    if not scope.limited:
        quals = list(SupplierQualification.objects.filter(supplier=supplier).select_related('category'))
        evals = list(SupplierEvaluation.objects.filter(supplier=supplier, state='confirmed').order_by('-confirmed_at')[:5])
        ratings = list(AnnualRating.objects.filter(supplier=supplier, state='approved').order_by('-year')[:3])
        licenses = list(SupplierLicense.objects.filter(supplier=supplier).order_by('expires_on')[:6])
        prof = SupplierProfile.objects.filter(supplier=supplier).first()
        management = {'qualifications': [{'category': str(q.category), 'status': q.get_status_display(), 'risk': q.get_risk_level_display()} for q in quals],
                      'evaluations': [{'period': e.period, 'total': str(e.total), 'grade': e.get_grade_display()} for e in evals],
                      'ratings': [{'year': r.year, 'grade': r.get_grade_display(), 'score': str(r.score or '')} for r in ratings],
                      'licenses': [{'type': l.license_type, 'expires': str(l.expires_on or ''), 'state': l.get_review_state_display()} for l in licenses],
                      'profile': {'legal': prof.legal_representative, 'address': prof.registered_address or prof.office_address} if prof else None}
    return {'id': str(supplier.pk), 'name': supplier.name, 'code': supplier.supplier_code, 'credit_code': supplier.unified_credit_code,
            'url': supplier_url(scope, supplier.pk), 'history_url': (reverse('workbench:supplier_history') + f'?supplier={supplier.pk}') if scope.links else '',
            'place': place, 'tags': tags,
            'metrics': {'contracts': len(items), 'confirmed': sum(r.state == 'confirmed' for r in items), 'extracted': money(extracted),
                        'extracted_n': sum(r.amount_state in EXTRACTED for r in items), 'verified': money(sum((r['effective_amount'] for r in ledger), ZERO)),
                        'verified_n': len(ledger), 'buildings': building_counts(items), 'quotes': len(quotes),
                        'first': ys[0] if ys else None, 'last': ys[-1] if ys else None},
            'yearly': [{'year': y or '未注明', 'contracts': v['contracts'], 'extracted': money(v['extracted']), 'verified': money(v['verified'])}
                       for y, v in sorted(yearly.items(), key=lambda kv: kv[0] or 9999)],
            'lines': [{'name': k, 'contracts': n} for k, n in lines.most_common()],
            'timeline': timeline[:60], 'comparisons': comparisons,
            'quote_files': [{'id': sid, 'file': name, 'rows': n} for (sid, name), n in Counter((q['source_id'], q['file']) for q in quotes).most_common(8)],
            'locations': evidence, 'management': management,
            'notes': {'amount': '合同文本金额可追溯到合同正文条款，未经核实；正式金额只计已核实台账。',
                      'performance': '履约评价、年度评级只显示已确认记录；没有记录时不推算分数。'}}

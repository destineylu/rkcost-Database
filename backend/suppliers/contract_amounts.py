"""合同金额归集 (CONTRACT-AMOUNT-1): traceable contract amount candidates for the historical contracts.

Order of evidence:
1. the amounts already saved from the contract text (BusinessMasterCandidate observations);
2. the amount clause of the contract documents already linked to the contract (.docx paragraphs, the
   text of a .doc), read only after the file's SHA256 matches the recorded one. No OCR: a scan has no text.

Each value keeps its file, fingerprint, paragraph and the clause around it. An extracted amount is shown
as 提取金额 and is never added to a formal total: only a verified ledger contract (through
master_data.decide) counts there.
"""
import re
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

RULE = 'CONTRACT-AMOUNT-1'
MIN_AMOUNT = Decimal('1000')
STRONG = re.compile(r'合同总价|合同金额|合同价款|合同总金额|合同总额|签约合同价|合同价格|合同价|总价款|总价为|含税总价|总金额|固定总价|包干价|含税价|价格为|总价')
KEY = re.compile(r'合同总价|合同金额|合同价款|合同总金额|合同总额|签约合同价|合同价格|合同价|总价款|总价为|含税总价|总金额|总费用|费用总计|总计|合计|共计|固定总价|包干价|含税价|价格为|总价')
MONEY = re.compile(r'([¥￥]\s*|RMB_?\s*|人民币\s*)?(\d{1,3}(?:[,，]\d{3})+(?:[.．]\d+)?|\d+(?:[.．]\d+)?)\s*(万元|元|圆)?')
UPPER = re.compile(r'[零壹贰叁肆伍陆柒捌玖拾佰仟萬万亿億元圆角分整正]{4,}')
SUPPLEMENT = re.compile(r'补充|增补|变更|签证')
DRAFT = re.compile(r'草稿|初稿|修改稿|修订稿|征求意见|审核意见|对比|批注|模板|范本')
NOT_CONTRACT = re.compile(r'报价|清单|预算|结算|验收|付款|发票|申请|请示|会议|纪要|方案|说明|评审|比价|询价|中标|招标|投标|进度|计划')
VAT = (Decimal('1.01'), Decimal('1.03'), Decimal('1.05'), Decimal('1.06'), Decimal('1.09'), Decimal('1.13'))
SIGNED = '已签订（有合同编号）'
DIGITS = dict(zip('零〇壹贰叁肆伍陆柒捌玖', [0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9]))
UNITS = {'拾': 10, '佰': 100, '仟': 1000}


def upper_value(text):
    """'壹拾贰万叁仟肆佰伍拾陆元柒角捌分' -> Decimal('123456.78'); None when it is not a well-formed amount."""
    text = text.replace('萬', '万').replace('億', '亿').replace('圆', '元').rstrip('整正')
    if '元' not in text:
        return None
    integer, _, fraction = text.partition('元')
    total, section, number = 0, 0, 0
    for ch in integer:
        if ch in DIGITS:
            number = DIGITS[ch]
        elif ch in UNITS:
            section += (number or 1) * UNITS[ch]
            number = 0
        elif ch in '万亿':
            total = (total + section + number) * (10000 if ch == '万' else 100000000)
            section = number = 0
        else:
            return None
    value = Decimal(total + section + number)
    found = re.fullmatch(r'(?:([零壹贰叁肆伍陆柒捌玖])角)?(?:零?([零壹贰叁肆伍陆柒捌玖])分)?', fraction)
    if found is None:
        return None
    if found[1]:
        value += Decimal(DIGITS[found[1]]) / 10
    if found[2]:
        value += Decimal(DIGITS[found[2]]) / 100
    return value if value > 0 else None


def number(text):
    try:
        return Decimal(text.replace(',', '').replace('，', '').replace('．', '.'))
    except InvalidOperation:
        return None


def money(value):
    return format(value.quantize(Decimal('0.01')), 'f')


LABEL = re.compile(r'不含税|除税|未税|税前|含增值税|含税|税金|税额|税费|税款|增值税|预付款|首付款|进度款|尾款|质保金|保证金|支付')
LABEL_KIND = {'不含税': 'excl', '除税': 'excl', '未税': 'excl', '税前': 'excl', '含增值税': 'incl', '含税': 'incl'}


def label(before):
    """What the nearest label in front of a number says it is: excl / incl / tax / part (a payment) / ''."""
    found = list(LABEL.finditer(before))
    if not found:
        return ''
    last = found[-1]
    # 不含税金额不变，补充协议总金额变更为：X — a new clause naming another price ends the label's reach.
    if re.search(r'[，,。；;].*?(?:' + KEY.pattern + ')', before[last.end():]):
        return ''
    return LABEL_KIND.get(last[0], 'tax' if '税' in last[0] else 'part')


def clause_amounts(text):
    """Amounts in the amount clauses of one paragraph: [{value, tax, upper, strong, mismatch, snippet}].

    strong: the clause names the contract price (合同总价, 合同金额…), not only a 合计/共计 line.
    mismatch: the amount in capitals and the one in figures of the clause differ slightly (a typo in one of them).
    """
    text = re.sub(r'\s+', '', text)
    found = {}
    uppers = {v for v in (upper_value(m[0]) for m in UPPER.finditer(text)) if v}

    def keep(value, kind, upper, strong, snippet):
        old = found.get(value)
        if old is None or (kind and not old['tax']) or (strong and not old['strong']):
            found[value] = {'value': value, 'tax': kind or (old['tax'] if old else ''), 'upper': upper or bool(old and old['upper']),
                            'strong': strong or bool(old and old['strong']), 'mismatch': False, 'snippet': snippet}

    for key in KEY.finditer(text):
        start = key.start()
        strong = bool(STRONG.fullmatch(key[0]))
        window = text[start:start + 160]
        for m in MONEY.finditer(window):
            if not (m[1] or m[3]):
                continue
            if window[m.end():m.end() + 1] in ('%', '％', '年', '月', '日', '个', '天'):
                continue
            value = number(m[2])
            if value is None:
                continue
            if m[3] == '万元':
                value *= 10000
            if value >= MIN_AMOUNT:
                position = start + m.start()
                keep(value, label(text[max(0, position - 40):position]), value in uppers, strong, text[max(0, start - 10):start + m.end() + 20][:160])
        # Amounts written in capitals: 合同总价为壹万玖仟零捌拾元整（大写）即19,080（小写）.
        for m in UPPER.finditer(window):
            value = upper_value(m[0])
            if value and value >= MIN_AMOUNT:
                position = start + m.start()
                keep(value, label(text[max(0, position - 40):position]), True, strong, text[max(0, start - 10):start + m.end() + 20][:160])
    figures = [v for v in found if v not in uppers]
    for upper in uppers & set(found):
        for value in figures:
            if abs(value - upper) <= value * Decimal('0.02') and not vat_pair(min(value, upper), max(value, upper)):
                found[value]['mismatch'] = found[upper]['mismatch'] = True
    return list(found.values())


def document_paragraphs(path):
    """(locator, text) of a .docx paragraph or a .doc line; empty for a file without text (a scan) or unreadable."""
    lower = path.lower()
    if lower.endswith('.docx'):
        with zipfile.ZipFile(path) as archive:
            member = archive.getinfo('word/document.xml')
            if member.file_size > 12 * 1024 * 1024:
                return []
            xml = ET.fromstring(archive.read(member))
        blocks = xml.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p')
        return [('p:%d' % n, ''.join(p.itertext())) for n, p in enumerate(blocks, 1)]
    if lower.endswith('.doc'):
        with open(path, 'rb') as stream:
            text = stream.read(8 * 1024 * 1024).decode('utf-16le', errors='ignore')
        return [('line:%d' % n, line) for n, line in enumerate(re.split(r'[\r\n\x07\x0b\x0c]+', text), 1) if KEY.search(line)]
    return []


def file_role(path):
    name = path.replace('/', '\\').rsplit('\\', 1)[-1]
    if DRAFT.search(name):
        return 'draft'
    if SUPPLEMENT.search(name):
        return 'supplement'
    if re.search('合同|协议', name) and not NOT_CONTRACT.search(name.replace('合同', '')):
        return 'contract'
    if NOT_CONTRACT.search(name):
        return 'other'
    return 'document'


def sha256(path):
    import hashlib
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def observations(row):
    """Every amount found for one contract: saved observations first, then the amount clauses of its documents."""
    from .history import local
    from .master_data import from_sheet, scaled_amount
    found, problems = [], Counter()
    by_sha = {s['sha256']: s for s in row.sources if s.get('sha256')}
    seen = set()
    for candidate in row.candidates.all():
        for o in candidate.payload.get('amounts') or []:
            if not isinstance(o, dict):
                continue
            value = scaled_amount(o)
            source = by_sha.get(o.get('source_sha256'))
            if value is None or value < MIN_AMOUNT or source is None:
                continue
            locator = (o.get('locator') or {}).get('block') or (o.get('locator') or {}).get('cell_range') or (o.get('locator') or {}).get('kind') or ''
            key = (source['sha256'], locator, value)
            if key in seen:
                continue
            seen.add(key)
            found.append({'value': value, 'path': source['path'], 'sha256': source['sha256'], 'locator': locator, 'snippet': '', 'tax': '',
                          'upper': False, 'strong': False, 'mismatch': False, 'method': o.get('method', ''), 'origin': 'saved', 'sheet': from_sheet(o),
                          'role': 'sheet' if from_sheet(o) else file_role(source['path'])})
    for source in row.sources:
        if source.get('extension') not in ('.doc', '.docx'):
            continue
        path = local(source['path'])
        try:
            if sha256(path) != source.get('sha256'):
                problems['file_changed'] += 1
                continue
            paragraphs = document_paragraphs(path)
        except (OSError, zipfile.BadZipFile, ET.ParseError, KeyError):
            problems['unreadable'] += 1
            continue
        role = file_role(source['path'])
        for locator, text in paragraphs:
            for item in clause_amounts(text):
                key = (source['sha256'], locator, item['value'])
                previous = next((f for f in found if (f['sha256'], f['locator'], f['value']) == key), None)
                if previous:   # the saved observation, now with its clause
                    previous.update({k: item[k] for k in ('snippet', 'tax', 'upper', 'strong', 'mismatch')})
                    continue
                seen.add(key)
                found.append({**item, 'path': source['path'], 'sha256': source['sha256'], 'locator': locator,
                              'method': 'CONTRACT_AMOUNT_CLAUSE', 'origin': 'clause', 'sheet': False, 'role': role})
    return found, problems


def vat_pair(small, large):
    return any(abs(small * rate - large) <= max(Decimal('1'), large * Decimal('0.0005')) for rate in VAT)


def choose(values):
    """(amount, rule) for the amounts of one contract document; (None, why not) when it has no single total."""
    distinct = sorted({v['value'] for v in values})
    if any(v['mismatch'] for v in values):
        return None, '大写与小写金额不一致：' + '、'.join(sorted({money(v['value']) for v in values if v['mismatch']})[:4])
    if len(distinct) == 1:
        return distinct[0], '合同文本中只有一个金额'
    # Tax amounts and tax-exclusive prices next to the tax-inclusive total.
    remaining = [d for d in distinct if not all(v['tax'] in ('tax', 'excl', 'part') for v in values if v['value'] == d)]
    if len(remaining) == 1:
        return remaining[0], '含税总价（另有不含税价或税额）'
    remaining = remaining or distinct
    without_net = [d for d in remaining if not any(vat_pair(d, other) for other in remaining if other > d)]
    if len(without_net) == 1:
        return without_net[0], '含税总价（另一金额为不含税价）'
    upper = sorted({v['value'] for v in values if v['upper'] and v['value'] in without_net})
    if len(upper) == 1:
        return upper[0], '大写与小写金额一致的总价'
    largest = without_net[-1]
    if len(without_net) > 2 and sum(without_net[:-1]) == largest:
        return largest, '总价等于其余分项金额之和'
    return None, '合同文本中有多个不同金额：' + '、'.join(money(v) for v in sorted(distinct, reverse=True)[:5])


def extract(row):
    """(state, amount, evidence, candidates, reason) for one historical contract. A contract verified in the ledger
    is 'verified'; the extracted amount is still kept next to it for comparison."""
    state, amount, evidence, candidates, reason = from_documents(row)
    if row.contract_id and row.contract.record_state == 'verified':
        evidence = {**evidence, 'ledger': row.contract.contract_number}
        return 'verified', amount, evidence, candidates, '合同台账已核实：%s，%s 元' % (row.contract.contract_number, money(row.contract.base_amount))
    return state, amount, evidence, candidates, reason


def from_documents(row):
    found, problems = observations(row)
    candidates = []
    for value in sorted({f['value'] for f in found}, reverse=True):
        items = [f for f in found if f['value'] == value]
        candidates.append({'amount': money(value), 'roles': sorted({f['role'] for f in items}), 'upper': any(f['upper'] for f in items),
                           'tax': sorted({f['tax'] for f in items if f['tax']}),
                           'evidence': [{k: f[k] for k in ('path', 'sha256', 'locator', 'snippet', 'method', 'origin')} for f in items[:4]]})
    text = [f for f in found if not f['sheet']]
    if is_supplement(row) and text:
        values = '、'.join(money(v) for v in sorted({f['value'] for f in text}, reverse=True)[:3])
        return 'missing', None, {}, candidates, '本身是补充协议（金额 %s），须作为原合同的补充协议核实，不单独计为合同' % values
    for roles, signed in ((('contract',), True), (('document',), True), (('draft',), False)):
        main = [f for f in text if f['role'] in roles]
        if main:
            break
    else:
        main, signed = [], False
    if main:
        files = defaultdict(list)
        for f in main:
            files[f['sha256']].append(f)
        per_file = [choose(items) for items in files.values()]
        failed = [why for value, why in per_file if value is None]
        if failed:
            return 'multiple', None, {}, candidates, failed[0][:300]
        totals = sorted({value for value, _ in per_file}, reverse=True)
        if len(totals) > 1:
            return 'multiple', None, {}, candidates, '文件夹中有 %d 份合同文书，金额不同：%s' % (len(files), '、'.join(money(v) for v in totals[:5]))
        value, rule = per_file[0]
        if not any(f['strong'] or f['upper'] for f in main if f['value'] == value):
            return 'unclear', None, {}, candidates, '金额只见于“合计/共计”等字样，未写明为合同总价：' + money(value)
        best = sorted((f for f in main if f['value'] == value), key=lambda f: (f['origin'] != 'clause', not f['strong'], not f['upper']))[0]
        evidence = {k: best[k] for k in ('path', 'sha256', 'locator', 'snippet', 'method', 'origin')}
        evidence['basis'] = rule
        check = cross_check(main, value)
        if signed and not check:
            return 'unclear', None, evidence, candidates, '金额只有一处表述，无法用大写金额或“不含税价＋税额”交叉核对：' + money(value)
        evidence['cross_check'] = check
        if not signed:
            return 'draft', None, evidence, candidates, '金额只见于草稿或未定稿文本：' + money(value)
        evidence['signed'] = SIGNED if row.code else '定稿合同文本（无合同编号）'
        supplements = sorted({money(f['value']) for f in text if f['role'] == 'supplement'})
        reason = rule + ('；另有补充协议金额 ' + '、'.join(supplements[:3]) + ' 未计入' if supplements else '')
        return 'extracted', value, evidence, candidates, reason
    if any(f['role'] == 'supplement' for f in text):
        return 'missing', None, {}, candidates, '只有补充协议中的金额，主合同金额缺失'
    if any(f['sheet'] for f in found):
        return 'sheet_only', None, {}, candidates, '只有报价表合计，不能直接作为合同总价'
    extensions = {s.get('extension') for s in row.sources}
    if problems['file_changed']:
        return 'missing', None, {}, candidates, '原件与归集时的指纹不一致，未读取'
    if not extensions & {'.doc', '.docx'}:
        if '.pdf' in extensions:
            return 'missing', None, {}, candidates, '合同只有 PDF 扫描件（不做 OCR）'
        return 'missing', None, {}, candidates, '没有合同文书（只有表格或图纸）'
    return 'missing', None, {}, candidates, '合同文书中没有找到金额条款'


def is_supplement(row):
    """A supplementary agreement filed as its own contract (补充协议…, or a number like RK-F-JS-2026-010-01)."""
    return bool(SUPPLEMENT.search(row.title) or re.search(r'-\d{4}-\d{2,4}-\d{1,2}$', row.code or ''))


def cross_check(values, value):
    """A second statement of the same amount in the contract text, or ''."""
    others = {v['value']: v for v in values if v['value'] != value}
    excl = [v for v, f in others.items() if f['tax'] == 'excl']
    tax = [v for v, f in others.items() if f['tax'] == 'tax']
    if any(abs(e + t - value) <= Decimal('0.02') for e in excl for t in tax):
        return '不含税价＋税额＝含税总价'
    if any(v['upper'] for v in values if v['value'] == value):
        return '大写与小写金额一致'
    if any(vat_pair(v, value) for v in others if v < value):
        return '与不含税价相差一个增值税率'
    return ''


def year_of(row):
    found = re.search(r'-(20\d{2})-', row.code or '')
    if found:
        return int(found[1])
    found = re.search(r'(20\d{2})年', row.folder)
    return int(found[1]) if found else None


def build(actor=None, rows=None):
    """Recompute the amount candidates; a value a person chose (amount_chosen_by) is kept. Returns counts."""
    import uuid
    from django.db import transaction
    from backend.core.models import AuditEvent
    from .models import HistoricalContract
    rows = rows if rows is not None else HistoricalContract.objects.exclude(state__in=('excluded', 'income')).select_related('contract').prefetch_related('candidates')
    counts = Counter()
    with transaction.atomic():
        for row in rows:
            state, amount, evidence, candidates, reason = extract(row)
            row.amount_candidates, row.amount_year = candidates, year_of(row)
            if row.amount_chosen_by_id and state != 'verified':
                counts['chosen'] += 1
                row.save(update_fields=['amount_candidates', 'amount_year', 'updated_at'])
                continue
            row.amount_state, row.extracted_amount, row.amount_evidence, row.amount_reason = state, amount, evidence, reason[:300]
            row.save(update_fields=['amount_state', 'extracted_amount', 'amount_evidence', 'amount_candidates', 'amount_reason', 'amount_year', 'updated_at'])
            counts[state] += 1
        if actor is not None:
            AuditEvent.objects.create(actor=actor, operation='supplier.history.amounts', entity_type='HistoricalContract',
                                      entity_id=uuid.uuid5(uuid.NAMESPACE_URL, RULE), idempotency_key=uuid.uuid4(), payload=dict(counts))
    return dict(counts)


def choose_value(actor, row, amount, note):
    """A person picks one of the candidate values of a contract with several amounts. Still unverified."""
    from django.core.exceptions import ValidationError
    from django.utils import timezone
    from . import master_data
    from .history import log
    actor = master_data.require(actor)
    from backend.workbench.pending_scope import require_historical
    require_historical(actor,row)
    if row.amount_state not in ('multiple', 'unclear'):
        raise ValidationError('只有金额存在歧义的合同才能选定候选金额')
    picked = next((c for c in row.amount_candidates if c['amount'] == amount), None)
    if picked is None:
        raise ValidationError('只能从该合同已提取的金额中选择')
    if not any(role in ('contract', 'document') for role in picked.get('roles', [])):
        raise ValidationError('不能将报价表合计或补充协议金额直接选为主合同总价')
    if len(note.strip()) < 4:
        raise ValidationError('请写明选择依据（至少4个字），如“协议书第三条合同总价”')
    evidence = dict(picked['evidence'][0])
    evidence.update(basis='人工选定：' + note.strip()[:200], signed=SIGNED if row.code else '定稿合同文本（无合同编号）')
    row.amount_state, row.extracted_amount, row.amount_evidence = 'chosen', Decimal(amount), evidence
    row.amount_reason = ('人工从 %d 个金额中选定' % len(row.amount_candidates))[:300]
    row.amount_chosen_by, row.amount_chosen_at = actor, timezone.now()
    row.save()
    log(actor, row, 'amount_choose', {'amount': amount, 'note': note.strip()[:200]})
    return row


# --- Statistics ------------------------------------------------------------------------------------
ANOMALIES = ('multiple', 'unclear', 'sheet_only', 'missing', 'draft')
EXTRACTED = ('extracted', 'chosen')


def formal_amounts():
    """{ledger contract id: verified amount with verified supplements}: the only amounts of a formal total."""
    from .services import effective_contracts
    return {r['contract'].pk: r['effective_amount'] for r in effective_contracts()}


def totals(rows):
    """Formal (verified ledger) and extracted amounts side by side; the two are never added together."""
    formal = formal_amounts()
    out = {'verified': Decimal('0'), 'verified_n': 0, 'extracted': Decimal('0'), 'extracted_n': 0, 'anomaly_n': 0,
           'by_state': Counter(), 'by_reason': Counter()}
    contracts = set()
    for state, amount, contract, reason in rows.values_list('amount_state', 'extracted_amount', 'contract_id', 'amount_reason'):
        out['by_state'][state] += 1
        if state == 'verified':
            out['verified_n'] += 1
            if contract in formal and contract not in contracts:
                contracts.add(contract)
                out['verified'] += formal[contract]
        elif state in EXTRACTED:
            out['extracted'] += amount or 0
            out['extracted_n'] += 1
        elif state in ANOMALIES:
            out['anomaly_n'] += 1
            out['by_reason'][reason_group(state, reason)] += 1
    return out


def reason_group(state, reason):
    """The anomaly batch a contract belongs to (its reason without the amounts)."""
    head = re.sub(r'（金额[^）]*）', '', reason.split('：')[0])
    return re.sub(r'\d+ 份', 'N 份', head)


def yearly(supplier, actor=None):
    """Per contract-number year: formal amount (verified ledger contracts with verified supplements, by signing
    year, exactly as the contract statistics) and, apart from it, the extracted amounts of unverified contracts."""
    from .services import effective_contracts
    years = defaultdict(lambda: {'verified': Decimal('0'), 'verified_n': 0, 'extracted': Decimal('0'), 'extracted_n': 0, 'anomaly_n': 0})
    for r in effective_contracts({'supplier': supplier.pk}):
        year = r['contract'].signed_date.year if r['contract'].signed_date else None
        years[year]['verified'] += r['effective_amount']
        years[year]['verified_n'] += 1
    for row in supplier.historical_contracts.exclude(state__in=('excluded', 'income')).only('amount_state', 'extracted_amount', 'amount_year'):
        if row.amount_state in EXTRACTED:
            years[row.amount_year]['extracted'] += row.extracted_amount or 0
            years[row.amount_year]['extracted_n'] += 1
        elif row.amount_state in ANOMALIES:
            years[row.amount_year]['anomaly_n'] += 1
    return [{'year': y, **v} for y, v in sorted(years.items(), key=lambda kv: (kv[0] is None, -(kv[0] or 0)))]

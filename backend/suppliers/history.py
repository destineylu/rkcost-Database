"""历史合同归集: supplier identity and de-duplicated contracts from the contract candidates already extracted.

Nothing here reads the original files again or runs OCR: it works only on the observations saved
in BusinessMasterCandidate.payload. An automatic attribution is a traceable link, not a business
confirmation: amounts count on the supplier dashboard only after a person confirms the contract,
which goes through master_data.decide() like every other ledger entry.
"""
import re
from collections import Counter, defaultdict
from decimal import Decimal
from types import SimpleNamespace

RULE = 'SUPPLIER-HISTORY-1'
# The owner side: our own companies and the property manager acting for them are never the supplier.
OWNER = re.compile('融科|联想|第一太平')
# Bank names come from the account details in a contract, not from a party.
BANK = re.compile('银行|信用社')
FRAGMENT = re.compile('鉴于|邀请|你方|我方|发包人|承包人|中标人|甲方|乙方|致：|致:|本人|作为|名称及|印章|是指|^由|^在|^与|^向|^经|^将|^和|^及|^为')
COMPANY = re.compile(r'(?:有限责任公司|股份有限公司|有限公司|公司|集团|事务所|研究院|设计院|中心|厂)$')
CODE = re.compile(r'RK[-－—–][A-Z]{1,3}[-－—–][A-Z]{1,4}[-－—–]\d{4}[-－—–]\d{2,4}(?:[-－—–]\d{1,2})?')
NUMBERED = re.compile(r'^\d{2,3}[\s　、.．]')
# Strength of one observation of a name: text read from a saved document counts most.
WEIGHT = {'DOCX_SAVED_PARAGRAPH': 3, 'BINARY_UTF16_NAME_HINT_UNVERIFIED': 2, 'NATIVE_SAVED_CELLS': 1, 'FILE_NAME_HINT_UNVERIFIED': 1}
DOCUMENT_METHODS = {'DOCX_SAVED_PARAGRAPH', 'BINARY_UTF16_NAME_HINT_UNVERIFIED'}

STATES = [('auto', '自动关联'), ('pending', '待确认'), ('conflict', '冲突'), ('unidentified', '无法识别供应商'),
          ('income', '收入合同（非供应商）'), ('confirmed', '供应商归属已确认'), ('excluded', '已排除')]


def clean_name(text):
    """Bracket and whitespace variants of one name written the same way."""
    text = re.sub(r'\s+', '', str(text or ''))
    return text.replace('(', '（').replace(')', '）').strip('，,。.;；:：、"“”\'')


def normalise_code(code):
    return re.sub(r'[－—–]', '-', code.upper())


def role(name):
    """'owner', 'bank', 'fragment' or 'party'."""
    if OWNER.search(name):
        return 'owner'
    if BANK.search(name):
        return 'bank'
    if FRAGMENT.search(name) or not 4 <= len(name) <= 40 or not COMPANY.search(name):
        return 'fragment'
    return 'party'


# Text in front of a name that shows it was read out of a sentence: '）北京某公司', '（盖章）北京某公司', '启动报告由北京某公司'.
LEAD = re.compile(r'[）)（(：:，,。]|由|与|为|盖章|报告|旗下|是指|作为')


def alias_key(name):
    """Writings of one company that differ only in brackets or a '市' after the city: 北京市某公司 = 北京某公司."""
    return re.sub(r'^(北京|上海|天津|重庆)市', r'\1', re.sub(r'[（）]', '', name))


def canonical_names(payloads, known=()):
    """{alias key: preferred writing} of the clean party names seen anywhere; known (existing) names win."""
    counts = Counter()
    for payload in payloads:
        for o in payload.get('supplier_names') or []:
            name = clean_name(o.get('value') if isinstance(o, dict) else o)
            if role(name) == 'party':
                counts[name] += 1
    preferred = {}
    balanced = lambda n: n.count('（') == n.count('）')
    for name, count in sorted(counts.items(), key=lambda item: (-balanced(item[0]), -item[1], item[0])):
        if not LEAD.search(name[:1]):   # '）与某公司' is a fragment, never the preferred writing
            preferred.setdefault(alias_key(name), name)
    for name in known:
        preferred[alias_key(clean_name(name))] = clean_name(name)
    return preferred


def resolve(raw, canon):
    """The party a raw observation names, or None for our own side, a bank or a fragment with no name in it."""
    name = clean_name(raw)
    kind = role(name)
    if kind in ('owner', 'bank'):
        return None
    # A name read with some of the sentence in front of it is the known name at its end.
    for start in range(1, len(name) - 5):
        tail = canon.get(alias_key(name[start:]))
        if tail and alias_key(tail) != alias_key(name) and (kind == 'fragment' or LEAD.search(name[:start])) and not OWNER.search(tail):
            return tail
    if kind == 'party':
        return canon.get(alias_key(name), name)
    return None


def contract_key(package, payload, title):
    """(key, contract folder, code). Copies of the source tree and sub-folders of one contract share a key."""
    rel = package.split('::', 1)[1] if '::' in package else package
    segments = [s for s in re.split(r'[\\/]', rel) if s]
    for index, segment in enumerate(segments):
        found = CODE.search(segment)
        if found:
            return 'code:' + normalise_code(found[0]), '/'.join(segments[:index + 1]), normalise_code(found[0])
    found = CODE.search(title or '')
    for index, segment in enumerate(segments):
        if index and NUMBERED.match(segment):
            folder = '/'.join(segments[:index + 1])
            return 'folder:' + folder, folder, normalise_code(found[0]) if found else ''
    folder = '/'.join(segments) or (title or '')
    return 'folder:' + folder, folder, normalise_code(found[0]) if found else ''


def group(candidates):
    """Contract candidates grouped into de-duplicated contracts: {key: {'folder', 'code', 'candidates'}}."""
    groups = {}
    for candidate in candidates:
        payload = candidate.payload
        key, folder, code = contract_key(payload.get('package') or candidate.title, payload, candidate.title)
        entry = groups.setdefault(key, {'folder': folder, 'code': code, 'candidates': []})
        entry['code'] = entry['code'] or code
        entry['candidates'].append(candidate)
    return groups


def merged(entry):
    """One payload for a contract: observations of every copy and sub-folder, each file once (by SHA256)."""
    payload = {'supplier_names': [], 'contract_codes': [], 'amounts': [], 'dates': [], 'sources': []}
    seen = set()
    for candidate in sorted(entry['candidates'], key=lambda c: str(c.pk)):
        for key in ('supplier_names', 'contract_codes', 'amounts', 'dates'):
            payload[key].extend(candidate.payload.get(key) or [])
        for source in candidate.payload.get('sources') or []:
            if source.get('sha256') not in seen:
                seen.add(source.get('sha256'))
                payload['sources'].append(source)
    return payload


def rank_parties(payload, canon):
    """[(name, score, has document evidence, first evidence)] most supported first."""
    score, documents, evidence = Counter(), set(), {}
    for o in payload.get('supplier_names') or []:
        if not isinstance(o, dict):
            continue
        name = resolve(o.get('value'), canon)
        if not name:
            continue
        method = o.get('method', '')
        score[name] += WEIGHT.get(method, 1)
        # The evidence shown is a contract document whenever one names the party; a sheet only otherwise.
        if method in DOCUMENT_METHODS and name not in documents:
            documents.add(name)
            evidence[name] = o
        evidence.setdefault(name, o)
    return [(name, value, name in documents, evidence[name]) for name, value in score.most_common()]


def kind_of(code):
    if code.startswith('RK-S-'):
        return 'income'
    if code.startswith('RK-F-'):
        return 'purchase'
    return 'unknown'


def classify(entry, canon):
    """The attribution of one contract from its observations alone: (state, parties, reason)."""
    payload = merged(entry)
    parties = rank_parties(payload, canon)
    kind = kind_of(entry['code'])
    if kind == 'income':
        return 'income', parties, '合同编号 %s 为收款合同，对方是客户，不是供应商' % entry['code']
    if not parties:
        return 'unidentified', parties, '资料中没有识别到我方以外的签约单位'
    if len(parties) == 1:
        if parties[0][2]:
            return 'auto', parties, '我方以外只有一家签约单位，且见于合同文书'
        return 'pending', parties, '供应商名称只出现在报价表等表格中，需确认'
    return 'pending', parties, '我方以外有 %d 家单位，需选定供应商' % len(parties)


def facts(entry, title):
    """Contract facts proposed from the merged observations (same rules as the 待处理 proposal)."""
    from datetime import date
    from .master_data import propose
    proposal = propose(SimpleNamespace(payload={**merged(entry), 'package': entry['folder']}, title=title))
    # A date outside the plausible range is a typo or another number read as a date: leave it to a person.
    if proposal['signed_date'] and not 2000 <= int(proposal['signed_date'][:4]) <= date.today().year + 1:
        proposal['signed_date'] = ''
    return proposal


# --- Persisting ---------------------------------------------------------------------------------
SIMULATED = '【模拟'
HUMAN_STATES = ('confirmed', 'excluded')


def is_simulated(text):
    return SIMULATED in (text or '')


def local(path):
    from backend.ingestion.source_paths import local_original, PROJECT_ROOT
    found = local_original(path)
    return str(found if found.is_absolute() else PROJECT_ROOT / found)


def folder_path(entry, payload):
    """The contract folder on this machine, from the first file under it."""
    last = entry['folder'].split('/')[-1]
    for source in payload['sources']:
        path = local(source.get('path', ''))
        index = path.find(SEP + last + SEP)
        if index >= 0:
            return path[:index + len(last) + 1]
    return local(payload['sources'][0]['path']).rsplit(SEP, 1)[0] if payload['sources'] else ''


SEP = chr(92)   # the Windows path separator
PRICE_ROWS = 'price_rows'


def supplier_index():
    from .models import Supplier
    return {alias_key(clean_name(s.name)): s for s in Supplier.objects.all() if not is_simulated(s.name)}


def supplier_for(name, index, actor):
    """The existing supplier with this name (any writing of it), else a new record marked as built from contracts."""
    import hashlib
    from .models import Supplier, SupplierChangeLog
    key = alias_key(name)
    if key in index:
        return index[key], False
    supplier = Supplier(supplier_code='HIS-' + hashlib.sha1(key.encode('utf-8')).hexdigest()[:12].upper(), name=name,
                        notes='由历史合同自动归集（%s）：名称取自合同文书。未经准入审批，不代表合格供应商。' % RULE)
    supplier.full_clean()
    supplier.save()
    SupplierChangeLog.objects.create(actor=actor, action='supplier_history_create', object_type='Supplier', object_id=supplier.pk,
                                     snapshot={'name': name, 'rule': RULE})
    index[key] = supplier
    return supplier, True


def build(actor):
    """Rebuild every historical contract from the saved candidates. Returns counts; never touches a decided row
    or an existing ledger contract, and never deletes anything."""
    from django.db import transaction
    from django.utils import timezone
    from backend.core.models import AuditEvent
    from .models import BusinessMasterCandidate, HistoricalContract, Supplier, SupplierContract
    candidates = [c for c in BusinessMasterCandidate.objects.filter(kind='contract').prefetch_related('decisions') if not is_simulated(c.title)]
    groups = group(candidates)
    real_suppliers = [s.name for s in Supplier.objects.all() if not is_simulated(s.name)]
    canon = canonical_names([c.payload for c in candidates], known=real_suppliers)
    counts = Counter()
    with transaction.atomic():
        index = supplier_index()
        ledger = {c.contract_number: c for c in SupplierContract.objects.select_related('supplier')}
        existing = {h.key: h for h in HistoricalContract.objects.all()}
        for key, entry in groups.items():
            payload = merged(entry)
            state, parties, reason = classify(entry, canon)
            title = entry['folder'].split('/')[-1][:250]
            proposal = facts(entry, title)
            proposal['folder_path'] = folder_path(entry, payload)
            proposal['evidence_local'] = local(proposal['evidence_path']) if proposal.get('evidence_path') else ''
            supplier = contract = None
            decided = next((d for c in entry['candidates'] for d in c.decisions.all() if d.outcome == 'confirmed'), None)
            names = {alias_key(p[0]) for p in parties}
            if decided:
                state, supplier, contract, reason = 'confirmed', decided.supplier, decided.contract, '沿用已有的业务确认'
            elif entry['code'] in ledger:
                contract = ledger[entry['code']]
                if alias_key(clean_name(contract.supplier.name)) in names or not parties:
                    supplier = contract.supplier
                    if contract.record_state == 'verified':
                        state, reason = 'confirmed', '合同编号已在台账登记为已核实合同，沿用台账'
                    else:
                        state, reason = 'auto', '合同编号已在台账登记（%s），沿用台账' % contract.get_record_state_display()
                else:
                    state, contract = 'conflict', None
                    reason = '合同编号已在台账登记为 %s，资料中的单位是 %s' % (contract_supplier(ledger[entry['code']]), '、'.join(p[0] for p in parties[:3]))
            elif state == 'auto':
                supplier, created = supplier_for(parties[0][0], index, actor)
                counts['suppliers_created'] += created
            values = dict(code=entry['code'], title=title, folder=entry['folder'][:500], kind=kind_of(entry['code']), state=state,
                          reason=reason[:300], supplier=supplier, contract=contract, copies=len(entry['candidates']), rule_version=RULE,
                          parties=[{'name': n, 'score': s, 'documents': d, 'evidence': {'path': local(e.get('source_path', '')), 'method': e.get('method', ''),
                                                                                         'locator': e.get('locator') or {}}} for n, s, d, e in parties[:8]],
                          facts=proposal, sources=[{'path': local(s.get('path', '')), 'sha256': s.get('sha256', ''), 'extension': s.get('extension', '')}
                                                   for s in payload['sources']])
            row = existing.get(key)
            if row and row.decided_by_id:
                counts['kept_decided'] += 1
                counts[row.state] += 1
                continue
            if row:
                for field, value in values.items():
                    setattr(row, field, value)
                row.save()
            else:
                row = HistoricalContract.objects.create(key=key, **values)
            row.candidates.set(entry['candidates'])
            counts[state] += 1
        from . import contract_amounts
        counts['amounts'] = contract_amounts.build(actor)
        counts['contracts'] = len(groups)
        counts['candidates'] = len(candidates)
        AuditEvent.objects.create(actor=actor, operation='supplier.history.build', entity_type='HistoricalContract', entity_id=__import__('uuid').uuid5(__import__('uuid').NAMESPACE_URL, RULE),
                                  idempotency_key=__import__('uuid').uuid4(), payload={k: v for k, v in counts.items()})
    return dict(counts)


def contract_supplier(contract):
    return contract.supplier.name


# --- A person's decisions -----------------------------------------------------------------------
def project_label(row):
    """The project a historical contract belongs to: its numbered project folder, else the contract itself."""
    for segment in row.folder.split('/'):
        if NUMBERED.match(segment):
            return segment.strip()[:250]
    return row.title


def signed_on(text):
    from datetime import date
    from .master_data import parse_date
    text = str(text or '').strip()
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    return parse_date(text)


def amount_of(text):
    try:
        value = Decimal(str(text or '').replace(',', '').replace('，', ''))
    except ArithmeticError:
        return None
    return value if value.is_finite() and value > 0 else None


def complete(values):
    """Number, a positive amount with a contract-text or hand-checked basis, a date and the evidence file."""
    return bool(values.get('contract_number') and values.get('evidence_path') and amount_of(values.get('amount'))
                and signed_on(values.get('signed_date')) and values.get('amount_basis') in ('合同正文', '人工核对原件'))


def file_name(path):
    return str(path).replace('/', SEP).rsplit(SEP, 1)[-1]


def log(actor, row, action, extra):
    import uuid
    from backend.core.models import AuditEvent
    from .models import SupplierChangeLog
    snapshot = {'key': row.key, 'title': row.title, 'state': row.state, 'supplier': row.supplier.name if row.supplier else '',
                'contract': str(row.contract_id or ''), **extra}
    SupplierChangeLog.objects.create(actor=actor, action='history_' + action, object_type='HistoricalContract', object_id=row.pk, snapshot=snapshot)
    AuditEvent.objects.create(actor=actor, operation='supplier.history.' + action, entity_type='HistoricalContract', entity_id=row.pk,
                              idempotency_key=uuid.uuid4(), payload={**snapshot, 'price_approval': False})


def confirm(actor, row, *, supplier_name='', values=None, note='', ledger=True):
    """A person confirms who the supplier of one historical contract is.

    When the contract number, an amount from the contract text (or entered from the original), the
    signing date and the evidence file are known, the contract also goes into the ledger as a verified
    contract through master_data.decide. Otherwise only the attribution is confirmed and no amount counts.
    """
    import uuid
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from django.utils import timezone
    from . import master_data
    from .models import HistoricalContract, SupplierContract, SupplierProject
    actor = master_data.require(actor)
    with transaction.atomic():
        row = HistoricalContract.objects.select_for_update().get(pk=row.pk)
        from backend.workbench.pending_scope import require_historical
        require_historical(actor,row,supplier_name)
        if row.decided_by_id:
            raise ValidationError('“%s”已由 %s 处理，不能重复确认' % (row.title, row.decided_by))
        if row.kind == 'income':
            raise ValidationError('收款合同的对方是客户，不归入供应商')
        name = clean_name(supplier_name) or (row.supplier.name if row.supplier else '') or (row.parties[0]['name'] if row.parties else '')
        if not name:
            raise ValidationError('“%s”没有识别出供应商，请填写供应商全称' % row.title)
        if role(name) != 'party':
            raise ValidationError('“%s”不像供应商全称（我方单位、银行或句子片段）' % name[:40])
        require_historical(actor,row,name)
        supplier, _ = supplier_for(name, supplier_index(), actor)
        facts_ = dict(row.facts)
        entered = {k: str(v).strip() for k, v in (values or {}).items() if str(v or '').strip()}
        if entered.get('amount') and not amount_of(entered['amount']):
            raise ValidationError('金额应为大于0的数字')
        if entered.get('signed_date') and not signed_on(entered['signed_date']):
            raise ValidationError('签订日期格式应为 2025-09-01')
        facts_.update(entered)
        if entered.get('amount'):
            facts_['amount_basis'] = '人工核对原件'
        contract, formal = row.contract, ''
        # Dates read from the files are often a start or acceptance date, so only a person checking one contract
        # (ledger=True from the contract page) puts it into the ledger; a batch confirms attribution only.
        if ledger and contract is None and entered.get('signed_date') and complete(facts_):
            contract, formal = enter_ledger(actor, row, supplier, facts_, note)
        row.state, row.supplier, row.contract = 'confirmed', supplier, contract
        if contract is not None and contract.record_state == 'verified':
            row.amount_state = 'verified'
        row.decided_by, row.decided_at, row.decision_note = actor, timezone.now(), (note.strip() or '确认供应商归属')[:500]
        row.facts = facts_
        row.save()
        log(actor, row, 'confirm', {'note': row.decision_note, 'formal': formal, 'entered': entered})
    return row, formal


def enter_ledger(actor, row, supplier, facts_, note):
    """(contract, message): the contract as a verified ledger contract through master_data.decide."""
    import uuid
    from django.core.exceptions import ValidationError
    from . import master_data
    from .models import SupplierContract, SupplierProject
    number = facts_['contract_number']
    if SupplierContract.objects.filter(contract_number=number).exists():
        return None, '合同编号 %s 已在台账登记，未重复入账' % number
    candidate = next((c for c in row.candidates.all() if facts_['evidence_path'] in {s.get('path') for s in c.payload.get('sources') or []}), None)
    if candidate is None:
        raise ValidationError('依据文件不在该合同的资料中')
    project_name = project_label(row)
    data = {'supplier_name': supplier.name, 'supplier_id': str(supplier.pk), 'contract_number': number, 'title': row.title,
            'project_name': project_name, 'signed_date': signed_on(facts_['signed_date']).isoformat(),
            'amount': format(amount_of(facts_['amount']).quantize(Decimal('0.01')), 'f'), 'evidence_path': facts_['evidence_path'],
            'confirmed_from': 'supplier_history',
            'evidence_reference': (file_name(facts_['evidence_path']) + '（历史合同归集确认；金额依据：' + facts_['amount_basis'] + '）')[:300]}
    project = SupplierProject.objects.filter(name=project_name).first()
    if project:
        data['project_id'] = str(project.pk)
    head = master_data.latest(candidate)
    decision = master_data.decide(actor, candidate.pk, outcome='confirmed', data=data, expected_decision=str(head.pk) if head else '',
                                  idempotency_key=uuid.uuid4(), reason=('历史合同归集确认：' + (note.strip() or '已核对原件，供应商与合同信息一致'))[:500])
    return decision.contract, '已作为已核实合同入台账'


def verify_amount(actor, row, *, amount, signed_date, contract_number='', note=''):
    """A person checks the amount against the original and types the signing date: the contract whose supplier is
    already confirmed goes into the ledger as a verified contract, and only then counts in formal totals."""
    from django.core.exceptions import ValidationError
    from django.db import transaction
    from . import contract_amounts, master_data
    from .models import HistoricalContract
    actor = master_data.require(actor)
    with transaction.atomic():
        row = HistoricalContract.objects.select_for_update().select_related('supplier', 'contract').get(pk=row.pk)
        from backend.workbench.pending_scope import require_historical
        require_historical(actor,row)
        if row.state != 'confirmed' or row.supplier is None:
            raise ValidationError('“%s”的供应商归属尚未确认，请先确认供应商' % row.title[:40])
        if row.contract_id:
            raise ValidationError('“%s”已在合同台账登记（%s）' % (row.title[:40], row.contract.contract_number))
        value, signed = amount_of(amount), signed_on(signed_date)
        if value is None:
            raise ValidationError('“%s”：金额应为大于0的数字' % row.title[:40])
        if signed is None:
            raise ValidationError('“%s”：请按协议书落款填写签订日期，如 2025-09-01' % row.title[:40])
        number = str(contract_number or '').strip() or row.code or row.facts.get('contract_number', '')
        if not number:
            raise ValidationError('“%s”没有合同编号，请填写' % row.title[:40])
        evidence = row.amount_evidence.get('path') or row.facts.get('evidence_path', '')
        if not evidence:
            raise ValidationError('“%s”没有金额依据文件，请在合同页处理' % row.title[:40])
        same = row.extracted_amount is not None and value == row.extracted_amount
        basis = '合同正文（提取金额经人工核对）' if same else '人工核对原件'
        facts_ = {**row.facts, 'contract_number': number, 'amount': format(value, 'f'), 'signed_date': signed.isoformat(),
                  'evidence_path': evidence, 'amount_basis': basis}
        contract, formal = enter_ledger(actor, row, row.supplier, facts_, note or ('核对提取金额与原件一致' if same else '按原件填写金额'))
        if contract is None:
            raise ValidationError(formal)
        row.contract, row.facts = contract, facts_
        row.amount_state = 'verified'
        row.amount_reason = ('合同台账已核实：%s，%s 元' % (number, contract_amounts.money(value)))[:300]
        row.save()
        log(actor, row, 'amount_verify', {'amount': format(value, 'f'), 'extracted': str(row.extracted_amount or ''), 'signed_date': signed.isoformat(),
                                          'note': note.strip()[:200], 'formal': formal})
    return row


def exclude(actor, row, note):
    """Not a supplier contract (or not a contract at all); the reason is kept."""
    from django.core.exceptions import ValidationError
    from django.utils import timezone
    from . import master_data
    actor = master_data.require(actor)
    from backend.workbench.pending_scope import require_historical
    require_historical(actor,row)
    if row.decided_by_id:
        raise ValidationError('“%s”已处理' % row.title)
    if len(note.strip()) < 4:
        raise ValidationError('排除需要写明原因（至少4个字）')
    row.state, row.decided_by, row.decided_at, row.decision_note = 'excluded', actor, timezone.now(), note.strip()[:500]
    row.save()
    log(actor, row, 'exclude', {'note': row.decision_note})
    return row


# --- Reading ------------------------------------------------------------------------------------
def visible(actor):
    """Historical contracts this account may see: a supplier-limited account only its own suppliers' attributed ones."""
    from .models import HistoricalContract
    from .services import scoped_suppliers, supplier_scope
    rows = HistoricalContract.objects.select_related('supplier', 'contract')
    if supplier_scope(actor) is not None:
        rows = rows.filter(supplier__in=scoped_suppliers(actor), state__in=('auto', 'confirmed'))
    return rows


def quotes(rows):
    """Excel price sources whose file is one of these contracts' files: {sha256: source with .rows}."""
    from django.db.models import Count
    from backend.core.models import NativeExcelSource
    shas = {s['sha256'] for row in rows for s in row.sources if s.get('sha256')}
    found = {}
    for source in NativeExcelSource.objects.filter(source_sha256__in=shas).annotate(rows=Count(PRICE_ROWS)):
        found.setdefault(source.source_sha256, source)
    return found


def decorate(rows):
    """Project, quote sources and contract files for display."""
    found = quotes(rows)
    for row in rows:
        row.project_name = project_label(row)
        row.quote_sources = [found[s['sha256']] for s in row.sources if s.get('sha256') in found]
        row.contract_files = [s for s in row.sources if s.get('extension') in ('.doc', '.docx', '.pdf')][:3]
        row.amount_text = row.facts.get('amount') or ''
    return rows


def summary(supplier):
    """What the supplier page shows about its history: attributed contracts, projects, files and quotes."""
    from . import contract_amounts
    rows = decorate(list(supplier.historical_contracts.exclude(state='excluded').select_related('contract')))
    return {'yearly': contract_amounts.yearly(supplier),'rows': sorted(rows, key=lambda r: (str(r.facts.get('signed_date') or ''), r.code), reverse=True),
            'confirmed': sum(r.state == 'confirmed' for r in rows), 'auto': sum(r.state == 'auto' for r in rows),
            'projects': len({r.project_name for r in rows}), 'quotes': sum(len(r.quote_sources) for r in rows),
            'files': sum(len(r.sources) for r in rows), 'participation': participation(supplier)}


def participation(supplier):
    """Contracts still waiting for a decision in which this supplier is one of the named parties."""
    from .models import HistoricalContract
    key = alias_key(clean_name(supplier.name))
    return [row for row in HistoricalContract.objects.filter(state__in=('pending', 'conflict'))
            if any(alias_key(p['name']) == key for p in row.parties)]

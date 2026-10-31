"""Conservative append-only reconciliation of existing evidence. Never OCR."""
import os, sys, json, re, hashlib, csv
from collections import defaultdict, Counter
from decimal import Decimal
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE', 'registry')
import django
django.setup()
from backend.core.models import (NativeExcelSource, NativeExcelPriceCandidate, ExcelPriceIntake,
    MachinePriceIntake, PriceEvidenceRelation, NativeExcelPartialPriceEvidence)
from scripts.ingest_native_reorganized_excel import sha_file, number
from scripts.inventory_reorganized_rk_contract_excels import CODE, stage

OUT = ROOT / 'runtime/registry/reorganized_2025_2026_excel/final-integration'
RULE = 'SOURCE_AND_ROW_RECONCILIATION_1'


def codes(value):
    return sorted({re.sub(r'[_ ]', '-', s.upper()) for s in CODE.findall(value or '')})


def clean(value):
    return re.sub(r'\s+', '', value or '').lower()


def vector(row):
    return (clean(row['item']), clean(row['spec']), clean(row['unit']),
            *[number(row[k]) for k in ('qty', 'rate', 'amount')])


def make_relation(left_kind, left_key, right_kind, right_key, relation, confidence, basis):
    key = hashlib.sha256(json.dumps([RULE, left_kind, left_key, right_kind, right_key, relation], ensure_ascii=False).encode()).hexdigest()
    return PriceEvidenceRelation(relation_key=key, left_kind=left_kind, left_key=left_key,
        right_kind=right_kind, right_key=right_key, relation=relation, confidence=Decimal(confidence), basis=basis, rule_version=RULE)


def save_links(rows):
    # Unique relation keys make both normal reruns and interrupted batch reruns idempotent.
    PriceEvidenceRelation.objects.bulk_create(rows, ignore_conflicts=True, batch_size=250)


def file_inventory():
    manifest = OUT / 'old-new-file-inventory.json'
    if manifest.exists():
        return json.loads(manifest.read_text(encoding='utf8'))
    rows = []
    for kind, root in [('OLD_FILE', ROOT / '融科/融科'), ('NEW_FILE', ROOT / '融科/融科2025-2026合同成本')]:
        for path in sorted(root.rglob('*')):
            if not path.is_file():
                continue
            rel = str(path.relative_to(root))
            row = {'kind': kind, 'path': str(path), 'relative_path': rel, 'bytes': path.stat().st_size,
                   'extension': path.suffix.lower(), 'codes': codes(rel), 'stage_candidate': stage(Path(rel))[0]}
            row['sha256'] = sha_file(path) if path.suffix.lower() in ('.pdf', '.xls', '.xlsx', '.xlsm') else ''
            rows.append(row)
            if len(rows) % 500 == 0:
                print('FILE_HASH', len(rows), flush=True)
    manifest.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf8')
    return rows


def main():
    inventory = file_inventory(); by_sha = defaultdict(list); by_code = defaultdict(list)
    for f in inventory:
        if f['kind'] != 'OLD_FILE': continue
        if f['sha256']: by_sha[f['sha256']].append(f)
        for code in f['codes']: by_code[code].append(f)
    links = []
    for f in inventory:
        if f['kind'] != 'NEW_FILE': continue
        matches = by_sha.get(f['sha256'], []) if f['sha256'] else []
        for old in matches:
            links.append(make_relation('FILE', f['relative_path'], 'OLD_FILE', old['path'], 'IDENTICAL_FILE_CONTENT', '1.0000',
                {'sha256': f['sha256'], 'same_bytes_only': True, 'business_identity_confirmed': False}))
        if not matches:
            possible = {x['path']: x for code in f['codes'] for x in by_code[code]}
            for old in possible.values():
                links.append(make_relation('FILE', f['relative_path'], 'OLD_FILE', old['path'], 'CONTRACT_CODE_CANDIDATE', '.7000',
                    {'shared_codes': sorted(set(f['codes']) & set(old['codes'])), 'new_stage': f['stage_candidate'],
                     'old_stage': old['stage_candidate'], 'business_identity_confirmed': False}))
    save_links(links); print('FILE_LINKS', len(links), flush=True)
    native_sources = {s.pk: s for s in NativeExcelSource.objects.all()}
    rows = []
    for r in NativeExcelPriceCandidate.objects.select_related('source', 'technical_resolution').exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ'):
        rate = r.unit_price_raw
        if hasattr(r, 'technical_resolution') and r.technical_resolution.disposition == 'COLUMN_ALIGNED_ARITHMETIC':
            rate = r.technical_resolution.verified_rate_raw
        rows.append({'kind': 'NATIVE', 'id': r.pk.hex, 'item': r.item_name, 'spec': r.specification, 'unit': r.unit,
            'qty': r.quantity_raw, 'rate': rate, 'amount': r.amount_raw, 'sha': r.source.source_sha256,
            'sheet': r.worksheet, 'row': r.source_row, 'path': r.source.relative_path,
            'codes': codes(r.source.contract_codes_candidate + ' ' + r.source.relative_path),
            'stage': r.source.document_stage_candidate, 'source_id': str(r.source_id)})
    for r in ExcelPriceIntake.objects.all():
        rows.append({'kind': 'EXCEL', 'id': r.pk.hex, 'item': r.item_name, 'spec': r.specification, 'unit': r.unit,
            'qty': r.quantity_raw, 'rate': r.unit_price_raw, 'amount': r.amount_raw, 'sha': r.source_sha256,
            'sheet': r.worksheet, 'row': r.original_row, 'path': r.source_path,
            'codes': codes(r.source_path), 'stage': r.price_stage, 'source_id': r.source_id})
    physical = defaultdict(list); by_code_item = defaultdict(list)
    for r in rows:
        physical[(r['sha'], r['sheet'], r['row'])].append(r)
        for code in r['codes']:
            by_code_item[(code, clean(r['item']), clean(r['unit']))].append(r)
    links = []
    for loc, group in physical.items():
        first = group[0]
        for other in group[1:]:
            exact = vector(first) == vector(other)
            # Two path receipts can be independent business contexts despite identical bytes.
            same_context = first['path'] == other['path'] and first['stage'] == other['stage']
            status = 'EXACT_DUPLICATE' if exact and same_context else 'IDENTICAL_CELL_CONTEXT_REVIEW' if exact else 'SOURCE_CELL_CONFLICT'
            links.append(make_relation(other['kind'], other['id'], first['kind'], first['id'], status,
                '1.0000' if exact else '.8000', {'sha256': loc[0], 'worksheet': loc[1], 'row': loc[2],
                    'same_context': same_context, 'left_source': other, 'right_source': first}))
    # Different prices/versions remain independent; group only as a review aid.
    for key, group in by_code_item.items():
        first = group[0]
        for other in group[1:]:
            if first['sha'] == other['sha']: continue
            if vector(first) != vector(other):
                links.append(make_relation(other['kind'], other['id'], first['kind'], first['id'], 'VERSION_OR_SUPPLIER_REVIEW', '.5000',
                    {'contract_code_candidate': key[0], 'left_source': other, 'right_source': first,
                     'supplier_and_stage_not_confirmed': True, 'do_not_merge': True}))
    save_links(links); print('EXCEL_ROW_LINKS', len(links), flush=True)
    partial_cells = {}; links = []
    for p in NativeExcelPartialPriceEvidence.objects.order_by('created_at', 'id'):
        rate_col = p.source_columns.get('rate')
        if not isinstance(rate_col, int): continue
        key = (str(p.source_id), p.worksheet, p.source_row, rate_col)
        if key in partial_cells:
            other = partial_cells[key]
            # Source column is exact; duplicated parser interpretations stay traceable.
            if number(p.unit_price_raw) == number(other.unit_price_raw) and clean(p.item_name) == clean(other.item_name):
                links.append(make_relation('PARTIAL', p.pk.hex, 'PARTIAL', other.pk.hex, 'EXACT_DUPLICATE', '1.0000',
                    {'source_id': key[0], 'worksheet': key[1], 'row': key[2], 'rate_column': key[3],
                     'reason': '相同来源、工作表、行与单价列的跨解析版本重复证据；保留原记录，统一查询折叠。'}))
        else:
            partial_cells[key] = p
    save_links(links); print('PARTIAL_CELL_ALIASES', len(links), flush=True)
    links = []; states = Counter()
    for p in list(MachinePriceIntake.objects.select_related('occurrence').all()):
        c = codes(p.group_key + ' ' + p.occurrence.original_path)
        candidates = {r['id']: r for code in c for r in by_code_item[(code, clean(p.item_name), clean(p.unit_raw))]}
        num = [number(v) for v in (p.quantity_raw, p.unit_price_raw, p.amount_raw)]
        exact = [r for r in candidates.values() if None not in num and num == [number(r[k]) for k in ('qty', 'rate', 'amount')]]
        name = clean(p.item_name)
        if re.search(r'合计|小计|总计|汇总|subtotal|^total$', name, re.I):
            state = 'NON_PRICE_OR_DUPLICATE_SUMMARY'
        elif exact:
            state = 'UNRESOLVED'  # Same values/code do not prove vendor, stage, floor or signed attachment identity.
        elif candidates and number(p.quantity_raw) is not None and any(number(r['qty']) == num[0] for r in candidates.values()):
            state = 'PDF_EXCEL_CONFLICT'
        elif c and not candidates:
            state = 'PDF_ONLY'
        else:
            state = 'UNRESOLVED'
        basis = {'pdf_sha256': p.source_sha256, 'pdf_source_id': p.source_id, 'pdf_record_id': p.source_record_id,
            'page': p.page, 'contract_code_candidates': c, 'exact_numeric_candidates': len(exact),
            'candidate_count': len(candidates), 'candidates': list(candidates.values())[:30],
            'approval': False, 'auto_suppress': False,
            'reason': '合同编号、名称、单位与数值比较；供应商、楼层及价格阶段未经共同证据确认，不自动折叠PDF。',
            'pdf_raw': {'item': p.item_name, 'unit': p.unit_raw, 'qty': p.quantity_raw, 'rate': p.unit_price_raw, 'amount': p.amount_raw}}
        links.append(make_relation('PDF', p.pk.hex, 'EXCEL_CANDIDATES', '', state,
            '.7500' if state == 'PDF_EXCEL_CONFLICT' else '.5000' if exact else '.0000', basis))
        states[state] += 1
        if len(links) == 500:
            save_links(links); links = []
    save_links(links)
    # Read historical machine registers, retaining source IDs and hashes as independent provenance.
    registers = []
    for register in Path(r'F:\程序\database-materials').rglob('processing-register.csv'):
        try:
            with register.open(encoding='utf-8-sig', newline='') as f:
                data = list(csv.DictReader(f))
            registers.append({'path': str(register), 'rows': len(data), 'source_ids': sorted({r.get('source_id', '') for r in data}),
                              'sha256': sha_file(register)})
        except Exception as exc:
            registers.append({'path': str(register), 'error': str(exc)})
    (OUT / 'historical-register-provenance.json').write_text(json.dumps(registers, ensure_ascii=False, indent=1), encoding='utf8')
    (OUT / 'reconciliation-summary.json').write_text(json.dumps({'pdf_statuses': dict(states), 'files': len(inventory),
        'historical_registers': len(registers), 'row_comparison_count': len(rows), 'matched_excel_auto_suppression': 0}, indent=2), encoding='utf8')
    print('PDF_STATES', dict(states), 'REGISTERS', len(registers), flush=True)


if __name__ == '__main__': main()

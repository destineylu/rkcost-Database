"""Tax basis and fee scope of each quote line's unit price, read from its source table header.

Historical unit prices mix tax-inclusive (含税单价), tax-exclusive (除税/不含税单价) and unstated tables, and some
"综合单价" already carry every fee except tax ("含税金外所有取费", 全费用). Treating all of them alike either taxes a
price twice or charges measures twice. The header of the price column (and failing that, the table title) is the
only evidence used; a file whose SHA-256 no longer matches, or a header that says nothing, gives "unknown" and the
line is reported, never guessed.
"""
import re
from functools import lru_cache
from pathlib import Path

from . import fee_samples as fs

EXCLUSIVE = re.compile(r'不含税|除税|税前|未含税|含税金外|含税费外|税金外|不含增值税|未含增值税')
INCLUSIVE = re.compile(r'含税|含增值税|税后')
ALL_FEES = re.compile(r'全费用|所有取费|全部取费|含税金外|含税费外|包干|一切费用')
COMPREHENSIVE = re.compile(r'综合单价')
HEADER_WORDS = re.compile(r'单位|数量|工程量|合价|金额|合计|总价|项目名称|名称')
TAX_LABELS = {'inclusive': '含税单价', 'exclusive': '不含税单价', 'unknown': '口径未注明'}
SCOPE_LABELS = {'all_fees': '单价已含除税金外全部取费', 'comprehensive': '综合单价', 'unknown': '取费范围未注明'}


def classify(column_text, table_text=''):
    """(tax, scope) from the price column header; the table title only decides when the column says nothing."""
    column_text, table_text = fs.clean(column_text), fs.clean(table_text)
    def tax_of(text):
        if not text:
            return None
        if EXCLUSIVE.search(text):
            return 'exclusive'
        if INCLUSIVE.search(text):
            return 'inclusive'
        return None
    tax = tax_of(column_text)
    if tax is None and table_text:
        has_ex, has_in = bool(EXCLUSIVE.search(table_text)), bool(INCLUSIVE.search(EXCLUSIVE.sub('', table_text)))
        tax = 'exclusive' if has_ex and not has_in else 'inclusive' if has_in and not has_ex else None
    scope = 'all_fees' if ALL_FEES.search(column_text) else 'comprehensive' if COMPREHENSIVE.search(column_text) else 'unknown'
    return tax or 'unknown', scope


def resolve(evidence):
    """Local path of the evidence's source workbook, or None."""
    from backend.ingestion.source_paths import local_original, SOURCE_HOME
    from backend.core.models import NativeExcelSource
    sha = evidence.get('sha') or ''
    source = NativeExcelSource.objects.filter(source_sha256=sha).only('original_root', 'relative_path').first() if sha else None
    candidates = []
    if source:
        candidates.append(local_original(str(Path(source.original_root) / source.relative_path)))
    if evidence.get('path'):
        raw = str(evidence['path'])
        candidates += [local_original(raw), SOURCE_HOME / raw, SOURCE_HOME / '融科2025-2026合同成本' / raw, SOURCE_HOME / '融科' / raw]
    return next((Path(c) for c in candidates if Path(c).is_file()), None)


@lru_cache(maxsize=256)
def sheet_cells(sha, sheet, path_text):
    """Rows of one sheet (first 3000) after a hash check, or an explanation string. Cached per process."""
    import hashlib
    path = Path(path_text)
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            return '原件与登记指纹不一致'
        import openpyxl, xlrd
        if path.suffix.lower() == '.xls':
            book = xlrd.open_workbook(str(path), on_demand=True)
            try:
                if sheet not in book.sheet_names():
                    return '未找到工作表'
                ws = book.sheet_by_name(sheet)
                return tuple(tuple(ws.cell_value(r, c) for c in range(min(ws.ncols, 40))) for r in range(min(ws.nrows, 3000)))
            finally:
                book.release_resources()
        book = openpyxl.load_workbook(str(path), read_only=True, data_only=True, keep_links=False)
        try:
            if sheet not in book.sheetnames:
                return '未找到工作表'
            return tuple(tuple(r) for r in book[sheet].iter_rows(values_only=True, max_row=3000, max_col=40))
        finally:
            book.close()
    except Exception as exc:          # unreadable: reported as unknown
        return f'原件无法读取（{type(exc).__name__}）'


def header_basis(sha, sheet, row, path_text):
    """(tax, scope, header text) from the nearest price header above the row."""
    rows = sheet_cells(sha, sheet, path_text)
    if isinstance(rows, str):
        return 'unknown', 'unknown', rows
    index = min(int(row), len(rows)) - 1
    for head in range(index - 1, -1, -1):
        texts = [fs.clean(v) for v in rows[head]]
        col = next((i for i, t in enumerate(texts) if '单价' in t and len(t) <= 24), None)
        if col is None or not any(HEADER_WORDS.search(t) for t in texts if len(t) <= 12):
            continue
        parts = [fs.clean(r[col]) for r in rows[max(0, head - 1):head + 1] if col < len(r) and isinstance(r[col], str)]
        below = rows[head + 1][col] if head + 1 < len(rows) and col < len(rows[head + 1]) else None
        if isinstance(below, str):            # two-row header, e.g. 金额 / 除税单价
            parts.append(fs.clean(below))
        column_text = ' '.join(p for p in parts if p)
        table_text = ' '.join(fs.clean(v) for r in rows[max(0, head - 3):head + 1] for v in r if isinstance(v, str))
        tax, scope = classify(column_text, table_text)
        return tax, scope, column_text[:40]
    return 'unknown', 'unknown', '未找到单价表头'


def line_basis(data):
    """Tax basis / fee scope of one line snapshot, with where it came from."""
    if data.get('tax_basis') in ('included', 'excluded'):
        return {'tax': 'inclusive' if data['tax_basis'] == 'included' else 'exclusive', 'scope': 'unknown',
                'origin': '正式价格记录', 'header': ''}
    evidence = data.get('reference_evidence') or {}
    if evidence.get('kind') in ('NATIVE', 'PARTIAL', 'EXCEL') and evidence.get('sha') and evidence.get('sheet') and evidence.get('row'):
        path = resolve(evidence)
        if path is None:
            return {'tax': 'unknown', 'scope': 'unknown', 'origin': '原件不可读', 'header': ''}
        tax, scope, header = header_basis(evidence['sha'], str(evidence['sheet']), int(evidence['row']), str(path))
        return {'tax': tax, 'scope': scope, 'origin': '原件表头', 'header': header}
    if data.get('source_type') in ('MANUAL', 'MANUAL_DRAFT') or not evidence:
        return {'tax': 'unknown', 'scope': 'unknown', 'origin': '手工录入或导入清单', 'header': ''}
    return {'tax': 'unknown', 'scope': 'unknown', 'origin': '来源未记录表头', 'header': ''}

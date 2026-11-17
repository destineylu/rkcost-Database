"""Read-only ledger of the framework agreement folder handed over for settlement.

Each sub-folder is one agreement package. The ledger only reads the original
files: it never registers sources, approves prices or creates contracts. Price
lists are previewed so staff can see what will enter settlement, and matched by
content hash against already ingested Excel sources.
"""
import hashlib
import os
import re
from functools import lru_cache
from pathlib import Path
from django.conf import settings

PRICE_WORDS = ('报价', '清单', '明细', '价格', '单价')
SPREADSHEETS = ('.xls', '.xlsx', '.xlsm')
DOCUMENTS = ('.doc', '.docx', '.pdf')
PREVIEW_ROWS = 60


def root():
    configured = getattr(settings, 'FRAMEWORK_AGREEMENT_ROOT', None) or os.environ.get('FRAMEWORK_AGREEMENT_ROOT')
    if configured:
        return Path(configured)
    if getattr(settings, 'NAS_DEPLOYMENT', False):
        return Path(settings.SOURCE_HOME) / '框架协议'
    return Path(__file__).resolve().parents[2] / '融科' / '框架协议'


def key_for(name):
    return hashlib.sha256(name.encode('utf8')).hexdigest()[:16]


def _sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@lru_cache(maxsize=512)
def _cached_sha(path_text, size, mtime):
    return _sha256(Path(path_text))


def file_sha(path):
    stat = path.stat()
    return _cached_sha(str(path), stat.st_size, stat.st_mtime_ns)


def _parties(name):
    found = re.findall(r'[（(]([^）)]+)[）)]', name)
    return [p for p in found if not re.fullmatch(r'[\d\s.\-—年月日]+', p)]


def _years(name):
    match = re.search(r'(20\d{2})\s*[-—~至]\s*(20\d{2})', name)
    if match:
        return match.group(1) + '–' + match.group(2)
    match = re.search(r'20\d{2}', name)
    return match.group(0) if match else ''


def _kind(path):
    suffix = path.suffix.lower()
    if suffix in SPREADSHEETS:
        return 'price'
    if suffix in DOCUMENTS:
        if any(word in path.stem for word in PRICE_WORDS):
            return 'price_doc'
        if '附件' in path.stem or '标准' in path.stem or '要求' in path.stem or '模板' in path.stem:
            return 'attachment'
        return 'contract'
    return 'other'


KIND_LABELS = {'price': '价格清单（Excel）', 'price_doc': '价格清单（文档）', 'contract': '协议正文',
               'attachment': '附件/标准', 'other': '其他文件'}


def _ingested_counts():
    """Return {sha256: (source_id, complete_rows, partial_rows)} for ingested Excel sources."""
    from django.db.models import Count
    from backend.core.models import NativeExcelSource
    result = {}
    sources = NativeExcelSource.objects.annotate(complete=Count('price_rows', distinct=True),
                                                 partial=Count('partial_price_rows', distinct=True))
    for source_id, sha, complete, partial in sources.values_list('id', 'source_sha256', 'complete', 'partial'):
        current = result.get(sha)
        if current is None or complete + partial > current[1] + current[2]:
            result[sha] = (source_id, complete, partial)
    return result


def scan(with_hashes=True):
    base = root()
    if not base.is_dir():
        return []
    ingested = _ingested_counts() if with_hashes else {}
    agreements = []
    for folder in sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name):
        files = []
        for path in sorted(p for p in folder.rglob('*') if p.is_file() and not p.name.startswith('~$')):
            kind = _kind(path)
            item = {'name': path.name, 'relative': path.relative_to(folder).as_posix(), 'kind': kind,
                    'kind_label': KIND_LABELS[kind], 'size_kb': max(1, round(path.stat().st_size / 1024)),
                    'suffix': path.suffix.lower().lstrip('.')}
            if with_hashes and kind == 'price':
                sha = file_sha(path)
                item['sha256'] = sha
                match = ingested.get(sha)
                item['ingested'] = bool(match)
                item['ingested_rows'] = (match[1] + match[2]) if match else 0
                item['source_id'] = match[0] if match else None
            files.append(item)
        price_files = [f for f in files if f['kind'] == 'price']
        agreements.append({
            'key': key_for(folder.name), 'name': folder.name, 'years': _years(folder.name),
            'parties': _parties(folder.name), 'files': files, 'file_count': len(files),
            'price_files': price_files, 'price_doc_count': sum(f['kind'] == 'price_doc' for f in files),
            'contract_count': sum(f['kind'] == 'contract' for f in files),
            'ingested_price_files': sum(1 for f in price_files if f.get('ingested')),
            'ingested_rows': sum(f.get('ingested_rows', 0) for f in price_files),
        })
    return agreements


def agreement_summary():
    try:
        agreements = scan(with_hashes=False)
    except OSError:
        return {'available': False, 'total': 0, 'with_price': 0}
    return {'available': root().is_dir(), 'total': len(agreements),
            'with_price': sum(1 for a in agreements if a['price_files'])}


def find(key):
    for agreement in scan():
        if agreement['key'] == key:
            return agreement
    return None


def preview(agreement, relative):
    """First non-empty rows of each worksheet in one listed price file."""
    from scripts.ingest_native_reorganized_excel import iter_workbook, text
    listed = {f['relative'] for f in agreement['price_files']}
    if relative not in listed:
        return None
    path = root() / agreement['name'] / relative
    sheets = []
    for sheet, stream, error in iter_workbook(path, limit_rows=5000):
        if error or stream is None:
            sheets.append({'name': sheet, 'error': error or '无法读取', 'rows': [], 'total': 0})
            continue
        rows, total, width = [], 0, 0
        for row_id, values in stream:
            cells = [text(v) for v in values]
            while cells and not cells[-1]:
                cells.pop()
            if not any(cells):
                continue
            total += 1
            if len(rows) < PREVIEW_ROWS:
                rows.append((row_id, cells))
                width = max(width, len(cells))
        sheets.append({'name': sheet, 'error': '', 'total': total, 'width': min(width, 14),
                       'rows': [(rid, (cells + [''] * width)[:14]) for rid, cells in rows]})
    return sheets

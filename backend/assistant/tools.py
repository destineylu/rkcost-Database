"""Read-only tools the assistant model calls. Each returns plain JSON-able data and never writes.

Every tool works inside the asking user's own permissions: price search uses the same union
of evidence stores as the price search page, files come from the user's file ledger, and the
SQL tool opens the database read-only.
"""
import re
import sqlite3
import statistics
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path, PureWindowsPath

from django.conf import settings
from django.db.models import Q

from backend.analysis.services import number
from backend.ingestion.unified_prices import canonical_unit, unified_queryset

KIND_LABELS = {'NATIVE': '原生Excel', 'PARTIAL': 'Excel单价证据', 'EXCEL': '第一批Excel', 'PDF': 'PDF识别', 'FORMAL': '已发布价格'}
CHECK_LABELS = {'MONEY_MATCH': '金额已复核', 'MONEY_MISMATCH_REVIEW': '数量×单价与合价不符', 'MONEY_NOT_CHECKABLE': '缺数量或合价'}
YEAR = re.compile(r'(?<!\d)(20\d{2})(?!\d)')
MAX_ROWS = 40
TEXT_LIMIT = 12000
# Tables holding passwords, sessions or keys are never readable through SQL.
SQL_BLOCKED = re.compile(r'\b(auth_user|auth_user_\w+|django_session|authtoken\w*|sqlite_\w+)\b', re.I)
SQL_WRITE = re.compile(r'\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex)\b', re.I)


class ToolError(Exception):
    """Shown to the model as the tool result so it can correct its call."""


def text_arg(args, key, limit=150, required=False):
    value = str(args.get(key) or '').strip()[:limit]
    if required and not value:
        raise ToolError(f'缺少参数 {key}')
    return value


def int_arg(args, key, default, low, high):
    try:
        return min(max(int(args.get(key, default)), low), high)
    except (TypeError, ValueError):
        return default


def published_ids():
    from backend.core.models import PricePublication
    return {str(v) for v in PricePublication.objects.filter(approved_scope__simulation_only=False)
            .values_list('price__source_snapshot__native_id', flat=True) if v}


def price_row(raw, published):
    item_id = str(uuid.UUID(str(raw['item_id'])))
    path = raw.get('path') or ''
    found = YEAR.findall(path)
    return {'id': raw['kind'] + ':' + item_id, 'item': raw['item'] or '', 'spec': (raw['spec'] or '')[:200],
            'unit': raw['unit_value'] or '', 'qty': raw['qty'] or '', 'rate': raw['rate'] or '', 'amount': raw['amount_value'] or '',
            'project': (raw['project'] or '')[:120], 'file': PureWindowsPath(path).name, 'path': path,
            'sheet': raw.get('sheet') or '', 'row': raw.get('row') or '', 'year': found[0] if found else '',
            'stage': raw.get('stage') or '', 'source': KIND_LABELS.get(raw['kind'], raw['kind']),
            'check': CHECK_LABELS.get(raw.get('status') or '', raw.get('status') or ''),
            'approval': '已批准' if item_id in published else '历史记录，未审批'}


def price_params(args):
    params = {'q': text_arg(args, 'q'), 'unit': text_arg(args, 'unit', 30), 'project': text_arg(args, 'project'),
              'stage': text_arg(args, 'stage', 60), 'spec': text_arg(args, 'spec'), 'building': text_arg(args, 'building', 40)}
    if args.get('include_pdf'):
        params['include_pdf'] = 'yes'
    return {k: v for k, v in params.items() if v}


def matching_prices(ctx, args, cap=3000):
    params = price_params(args)
    if not (params.get('q') or params.get('project') or params.get('spec')):
        raise ToolError('请至少给出 q（施工内容或材料关键词）、spec 或 project')
    years = (text_arg(args, 'year_from', 4), text_arg(args, 'year_to', 4))
    published = published_ids()
    rows = []
    for raw in unified_queryset(params, allowed_pdf=ctx['allowed_pdf'], actor=ctx['actor'], access_action='ai').iterator(chunk_size=1000):
        row = price_row(raw, published)
        if years[0] and (not row['year'] or row['year'] < years[0]):
            continue
        if years[1] and (not row['year'] or row['year'] > years[1]):
            continue
        rows.append(row)
        if len(rows) >= cap:
            break
    return rows


def summarize(values):
    values = sorted(values)
    if not values:
        return {}
    q = statistics.quantiles(values, n=4) if len(values) >= 4 else [values[0], statistics.median(values), values[-1]]
    return {'count': len(values), 'min': str(values[0]), 'p25': str(round(q[0], 2)), 'median': str(round(statistics.median(values), 2)),
            'p75': str(round(q[-1], 2)), 'max': str(values[-1])}


def rate_of(row):
    value = number(row['rate'])
    return value if value is not None and value > 0 else None


def unit_stats(rows):
    by_unit = defaultdict(list)
    for row in rows:
        value = rate_of(row)
        if value is not None:
            by_unit[canonical_unit(row['unit']) or '（无单位）'].append(value)
    return {unit: summarize(values) for unit, values in sorted(by_unit.items(), key=lambda x: -len(x[1]))[:6]}


# --- tools -----------------------------------------------------------------------------------

def search_prices(ctx, args):
    rows = matching_prices(ctx, args)
    limit = int_arg(args, 'limit', 20, 1, MAX_ROWS)
    files = Counter(r['file'] for r in rows)
    return {'total': len(rows), 'truncated_at_3000': len(rows) >= 3000, 'stats_by_unit': unit_stats(rows),
            'files': len(files), 'rows': rows[:limit],
            'note': '同一价格可能在多个阶段文件中重复出现；rows 只列前 %d 条，统计按全部匹配行计算' % limit}


def price_stats(ctx, args):
    rows = matching_prices(ctx, args)
    group = text_arg(args, 'group_by', 20) or 'project'
    keys = {'project': lambda r: r['project'] or '（项目不明）', 'year': lambda r: r['year'] or '（年份不明）',
            'file': lambda r: r['file'], 'unit': lambda r: canonical_unit(r['unit']) or '（无单位）',
            'item': lambda r: (r['item'] + ' ' + r['spec'])[:60], 'stage': lambda r: r['stage'] or '（阶段不明）'}
    if group not in keys:
        raise ToolError('group_by 只能是 ' + '、'.join(keys))
    unit = text_arg(args, 'unit', 30)
    groups = defaultdict(list)
    for row in rows:
        value = rate_of(row)
        if value is not None:
            groups[(keys[group](row), canonical_unit(row['unit']))].append((value, row['id']))
    output = []
    for (name, row_unit), members in sorted(groups.items(), key=lambda x: -len(x[1]))[:30]:
        stats = summarize([v for v, _ in members])
        output.append({'group': name, 'unit': row_unit, **stats, 'example_ids': [i for _, i in members[:3]]})
    return {'total_rows': len(rows), 'group_by': group, 'unit_filter': unit, 'groups': output}


def get_record(ctx, args):
    record = text_arg(args, 'id', 60, True)
    try:
        kind, rid = record.split(':', 1)
        uuid.UUID(rid)
    except ValueError:
        raise ToolError('id 应为 “类型:编号”，例如 NATIVE:xxxxxxxx-...')
    raw = unified_queryset({'kind': kind, 'record': rid, 'include_pdf': 'yes' if kind == 'PDF' else ''},
                           allowed_pdf=ctx['allowed_pdf'], actor=ctx['actor'], access_action='ai').first()
    if not raw:
        raise ToolError('记录不存在、已被折叠为重复，或当前账号无权查看')
    row = price_row(raw, published_ids())
    row['source_columns'] = str(raw.get('context_text') or '')[:1500]
    row['url'] = f'/prices/unified/{kind}/{rid}/'
    neighbours = []
    if kind == 'NATIVE':
        from backend.core.models import NativeExcelPriceCandidate
        item = NativeExcelPriceCandidate.objects.filter(pk=rid).first()
        if item:
            for other in NativeExcelPriceCandidate.objects.filter(source_id=item.source_id, worksheet=item.worksheet,
                                                                  source_row__gte=item.source_row - 6, source_row__lte=item.source_row + 6).order_by('source_row'):
                neighbours.append({'row': other.source_row, 'item': other.item_name, 'spec': other.specification[:120], 'unit': other.unit,
                                   'qty': other.quantity_raw, 'rate': other.unit_price_raw, 'amount': other.amount_raw, 'id': 'NATIVE:' + str(other.pk)})
    row['same_sheet_nearby'] = neighbours
    ctx['records'].add(row['id'])
    return row


def similar_cases(ctx, args):
    """Semantic search over the whole price corpus with the local embedding model (keyword fallback)."""
    from backend.analysis import services
    text = text_arg(args, 'description', 500, True)
    try:
        rows, meta = services.find(ctx['actor'], text, {}, ctx['allowed_pdf'], use_model=False, limit=int_arg(args, 'limit', 20, 1, 30))
    except Exception as exc:  # the embedding service may be down
        rows = matching_prices(ctx, {'q': ' '.join(text.split()[:3])})[:20]
        return {'mode': '关键词（语义服务不可用：%s）' % type(exc).__name__, 'rows': rows}
    published = published_ids()
    output = []
    for r in rows:
        row = price_row(r, published)
        row['work_item'] = r.get('work_item', '')
        row['match'] = r.get('match_reason', '')[:120]
        row['scope_notes'] = r.get('scope_notes', [])
        output.append(row)
    return {'mode': '本地语义检索', 'corpus': meta.get('corpus_count'), 'work_steps': meta.get('work_steps'), 'rows': output}


def file_rows(ctx):
    from backend.workbench import document_access
    from backend.workbench.data_progress import ledger_rows
    if document_access.enabled():
        # Recompute each time: tool context must not retain revoked file access.
        return ai_rows(ctx['actor'], ledger_rows(ctx['actor']))
    if ctx.get('files') is None:
        ctx['files'] = ledger_rows(ctx['actor'])
    return ctx['files']


def ai_rows(actor, rows):
    """Ledger rows backed by a registered file the actor may give to the AI: same path and hash,
    with both the ai and copy actions. One policy snapshot for all rows (checking each row on its
    own built two snapshots per row: about 6 seconds per tool call on the full ledger)."""
    from backend.workbench import document_access
    policy = document_access.Policy(actor)
    pairs = {(document_access.canonical_path(o.original_path), o.asset.sha256) for o in policy.occurrences('ai')
             if policy.allows('copy', o)}
    return [r for r in rows if (document_access.canonical_path(r['path']), r.get('sha256')) in pairs]


def search_files(ctx, args):
    terms = text_arg(args, 'q', 150, True).casefold().split()
    kind = text_arg(args, 'kind', 10)
    suffixes = {'excel': ('.xls', '.xlsx', '.xlsm'), 'word': ('.doc', '.docx'), 'pdf': ('.pdf',)}.get(kind)
    hits = []
    for row in file_rows(ctx):
        path = row['display_path']
        if suffixes and row['suffix'] not in suffixes:
            continue
        if all(t in path.casefold() for t in terms):
            hits.append({'path': path, 'type': row['suffix'], 'price_rows': int(row.get('native_complete_rows') or 0) + int(row.get('partial_rows') or 0),
                         'status': row.get('extraction_state') or row.get('technical_status') or ''})
    hits.sort(key=lambda h: (-h['price_rows'], h['path']))
    return {'total': len(hits), 'files': hits[:int_arg(args, 'limit', 30, 1, 60)]}


KIND_SUFFIXES = {'excel': ('.xls', '.xlsx', '.xlsm'), 'word': ('.doc', '.docx'), 'pdf': ('.pdf',)}


def search_documents(ctx, args):
    """Clauses and passages inside the originals the user may see (passage index, no OCR)."""
    from . import passages
    q = text_arg(args, 'q', 150, True)
    # Passage text goes to the model: the same files read_file accepts (with document permissions,
    # registered files with both the AI and text actions), so every hit can be read further.
    allowed = passages.allowed_paths(file_rows(ctx))
    if not passages.index_path().exists():
        raise ToolError('原件全文索引尚未建立，请改用 search_files 按文件名查找')
    limit = int_arg(args, 'limit', 8, 1, 20)
    suffixes = KIND_SUFFIXES.get(text_arg(args, 'kind', 10))
    hits, info = passages.search(q, allowed, suffixes=suffixes, limit=limit)
    mode = 'all'
    if not hits:
        hits, info = passages.search(q, allowed, suffixes=suffixes, limit=limit, any_term=True)
        mode = 'any'
    output = []
    for hit in hits:
        read = {'path': hit['path'], 'start': hit['start']}
        if hit['sheet']:
            read['sheet'] = hit['sheet']
        item = {'path': hit['path'], 'location': hit['loc'], 'text': hit['text'][:700], 'read_file_args': read}
        if hit['name_only']:
            item['matched_by'] = '文件名或文件夹名'
        if hit['same_text_count']:
            item['same_text_in_other_files'] = {'count': hit['same_text_count'], 'examples': hit['same_text_paths']}
        output.append(item)
    return {'matched_passages': info['matched_passages'],
            'match': '全部词命中' if mode == 'all' else '没有同时命中全部词的段落，以下为命中部分词的段落',
            'passages': output,
            'note': '段落来自原件文字（Word、Excel、PDF 文字层，扫描页没有文字）；引用时写出 path 与位置，需要上下文用 read_file_args 继续读'}


def allowed_file(ctx, path):
    # Models sometimes copy a JSON-escaped path ("D:\\\\程序\\\\…"); a Windows path never holds two
    # separators in a row, so repeated ones are collapsed before the ledger lookup.
    wanted = re.sub(r'[\\/]{2,}', lambda m: '\\', str(path).strip()).casefold()
    for row in file_rows(ctx):
        if row['display_path'].casefold() == wanted or row['path'].casefold() == wanted:
            from backend.workbench import document_access
            if document_access.enabled():
                occurrence = document_access.occurrence_for(row['path'], row['sha256'], ctx['actor'], 'ai')
                if not occurrence:
                    raise ToolError('文件不在AI授权范围内')
                document_access.require(ctx['actor'], 'copy', occurrence)
                from backend.workbench.document_views import source
                ctx['last_document_occurrence'] = occurrence.pk
                return source(occurrence)
            return Path(row['display_path'] if Path(row['display_path']).exists() else row['path'])
    from backend.workbench import document_access
    if document_access.enabled() and not document_access.is_admin(ctx['actor']):
        raise ToolError('文件不在AI授权范围内')
    # Contracts uploaded through 资料中心 are not in the file ledger; they are read through their candidate.
    from backend.suppliers.models import BusinessMasterCandidate
    if ctx['actor'].has_perm('suppliers.review_business_master') or ctx['actor'].is_superuser:
        for candidate in BusinessMasterCandidate.objects.filter(payload__package__startswith='upload::'):
            for source in candidate.payload.get('sources', []):
                if str(source.get('path', '')).casefold() == wanted:
                    return Path(source['path'])
    raise ToolError('文件不在当前账号可查看的资料台账中；请先用 search_files 找到完整路径')


def docx_text(path):
    with zipfile.ZipFile(path) as archive:
        xml = ET.fromstring(archive.read('word/document.xml'))
    ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    lines = []
    for block in xml.iter():
        if block.tag == ns + 'p':
            text = ''.join(block.itertext()).strip()
            if text:
                lines.append(text)
    return '\n'.join(lines)


def doc_text(path):
    # Old binary Word: the UTF-16 text runs, enough to read clauses; never treated as verified fields.
    data = path.read_bytes()[:8 * 1024 * 1024].decode('utf-16le', errors='ignore')
    runs = re.findall(r'[一-鿿A-Za-z0-9，。；：、（）()《》\-—.,:;%/ ]{6,}', data)
    return '\n'.join(run for run in runs if readable_run(run))


def readable_run(run):
    """Binary data decoded as UTF-16 reads as rare characters (戼区畯捲獥…); real Chinese text is
    almost all common characters (GB2312 level 1). Measured on 60 contract .doc files: text runs
    score 0.9 or more, binary runs 0.0-0.7."""
    cjk = [c for c in run if '一' <= c <= '鿿']
    if len(cjk) < 3:
        return True
    common = 0
    for char in cjk:
        try:
            common += 0xB0 <= char.encode('gb2312')[0] <= 0xD7
        except UnicodeEncodeError:
            pass
    return common / len(cjk) >= 0.8


def sheet_text(path, sheet, start, count):
    lines = []
    if path.suffix.lower() == '.xls':
        import xlrd
        book = xlrd.open_workbook(str(path), on_demand=True)
        names = book.sheet_names()
        target = book.sheet_by_name(sheet) if sheet in names else book.sheet_by_index(0)
        lines.append('工作表：' + '、'.join(names) + '；当前：' + target.name)
        for r in range(start - 1, min(target.nrows, start - 1 + count)):
            cells = [str(c.value).strip() for c in target.row(r)]
            if any(cells):
                lines.append(f'{r + 1}: ' + ' | '.join(cells))
        return '\n'.join(lines)
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        target = book[sheet] if sheet in book.sheetnames else book.worksheets[0]
        lines.append('工作表：' + '、'.join(book.sheetnames) + '；当前：' + target.title)
        for number_, values in enumerate(target.iter_rows(min_row=start, max_row=start + count - 1, values_only=True), start):
            cells = ['' if v is None else str(v).strip() for v in values]
            if any(cells):
                lines.append(f'{number_}: ' + ' | '.join(cells).rstrip(' |'))
    finally:
        book.close()
    return '\n'.join(lines)


def pdf_text(path, page, count):
    # Only the text layer; scanned pages come back empty and are reported as such (no OCR).
    import pypdfium2
    document = pypdfium2.PdfDocument(str(path))
    try:
        total = len(document)
        parts = [f'共 {total} 页']
        for index in range(page - 1, min(total, page - 1 + count)):
            text = document[index].get_textpage().get_text_range().strip()
            parts.append(f'--- 第 {index + 1} 页 ---\n' + (text or '（本页没有文字层，可能是扫描件；系统不做 OCR）'))
        return '\n'.join(parts)
    finally:
        document.close()


def read_file(ctx, args):
    path = allowed_file(ctx, text_arg(args, 'path', 500, True))
    if not path.exists():
        raise ToolError('原件不在本机，无法读取')
    from backend.workbench import document_access
    if document_access.enabled():
        candidates = [r for r in file_rows(ctx) if str(path).casefold() in (str(r['display_path']).casefold(), str(r['path']).casefold())]
        from backend.core.models import SourceOccurrence
        occurrence = SourceOccurrence.objects.select_related('asset').filter(pk=ctx.get('last_document_occurrence')).first()
        if occurrence:
            document_access.require(ctx['actor'], 'ai', occurrence)
        if not occurrence:
            raise ToolError('文件不在AI授权范围内')
        document_access.require(ctx['actor'], 'copy', occurrence)
        from backend.workbench.document_views import source
        path = source(occurrence)
        document_access.audit(ctx['actor'], 'ai_read', occurrence)
    suffix = path.suffix.lower()
    start = int_arg(args, 'start', 1, 1, 100000)
    try:
        if suffix == '.docx':
            text = docx_text(path)
        elif suffix == '.doc':
            text = doc_text(path)
        elif suffix in ('.xlsx', '.xlsm', '.xls'):
            text = sheet_text(path, text_arg(args, 'sheet', 100), start, int_arg(args, 'rows', 80, 1, 200))
            start = 1
        elif suffix == '.pdf':
            text = pdf_text(path, start, int_arg(args, 'pages', 3, 1, 8))
            start = 1
        elif suffix in ('.txt', '.csv'):
            text = path.read_text(encoding='utf-8', errors='ignore')
        else:
            raise ToolError('这种文件（%s）不能读取文字，只能打开原件查看' % suffix)
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError('读取失败：' + type(exc).__name__)
    if suffix in ('.docx', '.doc', '.txt', '.csv'):
        # For running text, start is a character offset so long contracts can be read in parts.
        text = text[start - 1:]
    ctx['files_read'].add(str(path))
    return {'path': str(path), 'chars': len(text), 'text': text[:TEXT_LIMIT],
            'more': len(text) > TEXT_LIMIT and (('继续读取请用 start=%d' % (start + TEXT_LIMIT)) if suffix in ('.docx', '.doc', '.txt', '.csv') else '换 start 读后续行或页')}


def contracts(ctx, args):
    from backend.core.models import ContractVersion
    from backend.suppliers.master_data import from_sheet
    from backend.suppliers.models import BusinessMasterCandidate, SupplierContract
    term = text_arg(args, 'q', 150, True)
    ledger = SupplierContract.objects.select_related('supplier', 'project').filter(
        Q(contract_number__icontains=term) | Q(title__icontains=term) | Q(supplier__name__icontains=term) | Q(project__name__icontains=term))[:20]
    versions = ContractVersion.objects.select_related('cluster').filter(Q(name__icontains=term) | Q(business_number__icontains=term))[:20]
    candidates = BusinessMasterCandidate.objects.filter(kind='contract', title__icontains=term).prefetch_related('decisions')[:20]

    def values(payload, key):
        return list(dict.fromkeys(str(o.get('value') if isinstance(o, dict) else o) for o in payload.get(key) or []))[:6]
    from backend.workbench.home_data import contract_price_status
    return {
        'ledger': [{'number': c.contract_number, 'title': c.title, 'supplier': c.supplier.name, 'project': c.project.name,
                    'signed': str(c.signed_date or ''), 'amount': str(c.base_amount), 'state': c.get_record_state_display()} for c in ledger],
        'agreements': [{'name': v.name, 'number': v.business_number or '', 'kind': v.cluster.kind, 'authority': v.authority_state,
                        'valid': f'{v.validity_from or ""}~{v.validity_to or ""}', 'price_status': contract_price_status(v)[0]} for v in versions],
        'document_candidates': [{'title': c.title, 'state': (c.decisions.order_by('-created_at').first().outcome if c.decisions.exists() else '待确认'),
                                 'suppliers': values(c.payload, 'supplier_names'), 'numbers': values(c.payload, 'contract_codes'),
                                 'amounts_in_contract_text': values({'amounts': [o for o in c.payload.get('amounts') or [] if not from_sheet(o)]}, 'amounts'),
                                 'totals_in_quote_sheets': values({'amounts': [o for o in c.payload.get('amounts') or [] if from_sheet(o)]}, 'amounts'),
                                 'dates': values(c.payload, 'dates'),
                                 'files': [s.get('path') for s in c.payload.get('sources', [])][:5]} for c in candidates],
        'note': 'document_candidates 是程序从合同文件中识别的线索，未经确认；ledger 是合同台账。totals_in_quote_sheets 是报价表里的合计或小计，可能只是合同的一部分，不能当合同总价；合同总价要以合同正文为准（可用 read_file 读合同正文核实）'}


def suppliers(ctx, args):
    """Suppliers with their ledger contracts and the historical contracts grouped from the contract files."""
    from backend.suppliers import contract_amounts, history
    from backend.suppliers.models import BusinessMasterCandidate
    from backend.suppliers.services import effective_contracts, scoped_suppliers, supplier_scope
    term = text_arg(args, 'q', 150, True)
    year_from = int_arg(args, 'year_from', 0, 0, 2100)
    actor = ctx['actor']
    scope = supplier_scope(actor)
    found = scoped_suppliers(actor).filter(Q(name__icontains=term) | Q(supplier_code__icontains=term))[:8]
    if not found:
        key = history.alias_key(history.clean_name(term))
        found = [s for s in scoped_suppliers(actor) if key and key in history.alias_key(s.name)][:8]
    output = {'suppliers': [], 'document_candidates': []}
    for s in found:
        verified = effective_contracts({'supplier': s.pk, **({'_supplier_scope': scope} if scope is not None else {})})
        by_year = defaultdict(lambda: Decimal('0'))
        for r in verified:
            if r['contract'].signed_date and r['contract'].signed_date.year >= year_from:
                by_year[r['contract'].signed_date.year] += r['effective_amount']
        rows = history.decorate(list(history.visible(actor).filter(supplier=s).exclude(state='excluded')))
        output['suppliers'].append({
            'name': s.name, 'code': s.supplier_code, 'url': f'/suppliers/records/{s.pk}/',
            'verified_contracts': [{'number': r['contract'].contract_number, 'title': r['contract'].title, 'signed': str(r['contract'].signed_date or ''),
                                    'amount_with_supplements': str(r['effective_amount']), 'project': r['contract'].project.name,
                                    'url': f"/suppliers/contracts/{r['contract'].pk}/"} for r in verified][:20],
            'verified_amount_by_year': {str(k): str(v) for k, v in sorted(by_year.items())},
            'historical_contracts': [{'title': r.title, 'number': r.code, 'project': r.project_name, 'state': r.get_state_display(),
                                      'signed_date_from_files': r.facts.get('signed_date', ''), 'year': r.amount_year,
                                      'amount_state': r.get_amount_state_display(), 'extracted_amount_unverified': str(r.extracted_amount or ''),
                                      'amount_clause': r.amount_evidence.get('snippet', '')[:120], 'folder': r.facts.get('folder_path', ''),
                                      'quote_files': [q.relative_path for q in r.quote_sources][:3], 'url': f'/suppliers/history/{r.pk}/'}
                                     for r in rows][:40],
            'historical_contract_count': len(rows), 'projects': len({r.project_name for r in rows}),
            'yearly': [{'year': y['year'], 'verified_amount': str(y['verified']), 'verified_contracts': y['verified_n'],
                        'extracted_amount_unverified': str(y['extracted']), 'extracted_contracts': y['extracted_n'], 'amount_anomalies': y['anomaly_n']}
                       for y in contract_amounts.yearly(s) if not year_from or (y['year'] or 0) >= year_from]})
    if scope is None:
        for c in BusinessMasterCandidate.objects.filter(kind='supplier', title__icontains=term)[:10]:
            files = list(dict.fromkeys(o.get('source_path') for o in c.payload.get('observations', [])))[:5]
            output['document_candidates'].append({'name': c.title, 'files': files})
    output['note'] = ('正式金额只认 verified_contracts / yearly.verified_amount（已核实合同＋已核实补充协议）；'
                      'extracted_amount_unverified 是从合同正文条款提取的金额，回答时须单独列出并注明“提取金额，未核实”，绝不能与正式金额相加。'
                      'historical_contracts 是从合同资料归集的历史合同，“供应商归属已确认”只确认了供应商是谁，不代表金额已核实。'
                      '回答中用 [名称](url) 给出供应商和合同的链接。')
    return output


def supplier_projects(ctx, args):
    """Which suppliers took part in contracts whose name or folder matches every keyword."""
    from backend.suppliers import history
    terms = text_arg(args, 'q', 150, True).split()[:5]
    rows = history.visible(ctx['actor']).exclude(state__in=('excluded', 'income'))
    for term in terms:
        rows = rows.filter(Q(title__icontains=term) | Q(folder__icontains=term))
    rows = history.decorate(list(rows[:300]))
    grouped = defaultdict(list)
    for r in rows:
        if r.supplier:
            grouped[(r.supplier.name, str(r.supplier.pk))].append(r)
        else:
            for p in r.parties[:4]:
                grouped[(p['name'], '')].append(r)
    result = [{'supplier': name, 'url': f'/suppliers/records/{pk}/' if pk else '', 'attributed': bool(pk), 'contract_count': len(items),
               'contracts': [{'title': r.title, 'number': r.code, 'project': r.project_name, 'state': r.get_state_display(),
                              'url': f'/suppliers/history/{r.pk}/'} for r in items[:8]]}
              for (name, pk), items in sorted(grouped.items(), key=lambda kv: -len(kv[1]))]
    return {'matched_contracts': len(rows), 'suppliers': result[:30],
            'note': 'attributed=false 表示该单位只是资料中出现的候选，尚未确定为该合同供应商。回答中用 [名称](url) 给出链接。'}


def supplier_insight(ctx, args):
    """Supplier cockpit analytics (排名、集中度、风险提示、地域分布、年度趋势、业务线、同名清单比价、单个供应商合作历史)."""
    from backend.suppliers import cockpit, insight
    question = text_arg(args, 'q', 300, True)
    result = insight.answer(ctx['actor'], question, scope=cockpit.Scope(ctx['actor'], 'ai'))
    return insight.for_model(result)


def find_anomalies(ctx, args):
    rows = matching_prices(ctx, args)
    mismatches = [r for r in rows if r['check'] == CHECK_LABELS['MONEY_MISMATCH_REVIEW']][:15]
    groups = defaultdict(list)
    for row in rows:
        groups[(row['item'].strip(), row['spec'].strip()[:60], canonical_unit(row['unit']), row['rate'])].append(row)
    duplicates = [{'item': k[0], 'spec': k[1], 'unit': k[2], 'rate': k[3], 'count': len(v), 'files': sorted({r['file'] for r in v})[:6],
                   'ids': [r['id'] for r in v[:4]]} for k, v in groups.items() if len({r['file'] for r in v}) > 1]
    duplicates.sort(key=lambda d: -d['count'])
    outliers = []
    by_item = defaultdict(list)
    for row in rows:
        value = rate_of(row)
        if value is not None:
            by_item[(row['item'].strip()[:30], canonical_unit(row['unit']))].append((value, row))
    for (item, unit), members in by_item.items():
        if len(members) < 5:
            continue
        median = statistics.median(v for v, _ in members)
        for value, row in members:
            if median and (value > median * 3 or value < median / 3):
                outliers.append({**{k: row[k] for k in ('id', 'item', 'spec', 'unit', 'rate', 'file', 'sheet', 'row')}, 'group_median': str(round(median, 2))})
    return {'rows_checked': len(rows), 'amount_mismatches': mismatches, 'repeated_across_files': duplicates[:15],
            'outliers_vs_same_item_median': outliers[:20],
            'note': '重复指同名同规格同单价出现在多个文件，可能是同一价格在不同阶段文件中重复，也可能是录入重复'}


def review_status(ctx, args):
    from backend.core.models import ContractPriceSubmission, NativeExcelSource, PricePublication
    from backend.suppliers.models import BusinessMasterCandidate, BusinessMasterDecision
    term = text_arg(args, 'q', 150)
    sources = NativeExcelSource.objects.all()
    if term:
        sources = sources.filter(Q(relative_path__icontains=term) | Q(project_group_candidate__icontains=term) | Q(contract_codes_candidate__icontains=term))
    return {
        'excel_sources_by_state': dict(Counter(sources.values_list('parsing_state', flat=True))),
        'price_publications': PricePublication.objects.filter(approved_scope__simulation_only=False).count(),
        'price_batches_submitted': ContractPriceSubmission.objects.count(),
        'master_candidates': {'contract': BusinessMasterCandidate.objects.filter(kind='contract').count(),
                              'supplier': BusinessMasterCandidate.objects.filter(kind='supplier').count(),
                              'decided': dict(Counter(BusinessMasterDecision.objects.values_list('outcome', flat=True)))},
        'meaning': '历史价格默认是“历史记录，未审批”，可作参考和报价依据；已批准价格经提交人以外的一人确认发布'}


def database_schema(ctx, args):
    from django.apps import apps
    wanted = text_arg(args, 'q', 60).casefold()
    output = []
    for model in apps.get_models():
        table = model._meta.db_table
        if SQL_BLOCKED.search(table) or not table.startswith(('core_', 'suppliers_', 'quotation_')):
            continue
        doc = (model.__doc__ or '').strip().split('\n')[0][:100]
        if wanted and wanted not in table.casefold() and wanted not in doc.casefold():
            continue
        output.append({'table': table, 'about': doc if not doc.startswith(model.__name__ + '(') else '',
                       'columns': [f.column for f in model._meta.concrete_fields]})
    return {'tables': output[:40]}


def sql_query(ctx, args):
    sql = text_arg(args, 'sql', 3000, True).rstrip(';').strip()
    if ';' in sql or not re.match(r'(?is)^\s*(select|with)\b', sql) or SQL_WRITE.search(sql) or SQL_BLOCKED.search(sql):
        raise ToolError('只允许一条 SELECT 查询，且不能读取账号、会话表')
    from django.db import connection
    connection.ensure_connection()
    raw = connection.connection
    deadline = time.monotonic() + 15
    # query_only makes SQLite itself refuse any write for the duration of this query.
    raw.execute('PRAGMA query_only = ON')
    raw.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)
    try:
        cursor = raw.execute('SELECT * FROM (' + sql + ') LIMIT 201')
        columns = [c[0] for c in cursor.description]
        rows = cursor.fetchmany(201)
    except sqlite3.Error as exc:
        raise ToolError('SQL 错误：' + str(exc)[:200])
    finally:
        raw.set_progress_handler(None, 0)
        raw.execute('PRAGMA query_only = OFF')
    return {'columns': columns, 'rows': [[str(v)[:200] if v is not None else None for v in r] for r in rows[:200]],
            'truncated': len(rows) > 200}


def my_quotes(ctx, args):
    from backend.quotation.models import QuoteDraft
    from backend.quotation.services import summary
    quotes = QuoteDraft.objects.filter(owner=ctx['actor']).order_by('-updated_at')
    term = text_arg(args, 'q')
    if term:
        quotes = quotes.filter(name__icontains=term)
    output = []
    for quote in quotes[:10]:
        lines = [{'name': l.reference_snapshot.get('name'), 'unit': l.reference_snapshot.get('unit'), 'rate': l.reference_snapshot.get('unit_price'),
                  'qty': str(l.quantity or '')} for l in quote.lines.all()[:40]]
        try:
            total = summary(quote).get('total')
        except Exception:
            total = None
        output.append({'name': quote.name, 'url': f'/quotations/{quote.pk}/', 'lines': lines, 'total': str(total or '')})
    return {'quotes': output}


TOOLS = {
    'search_prices': (search_prices, '按关键词查历史价格（所有来源，含未审批历史记录）。参数：q 必填（空格分隔多个词须同时命中），可选 unit、project、spec、stage、building、year_from、year_to、include_pdf、limit≤40。返回全部匹配行的按单位统计和前 limit 行，每行有 id。'),
    'price_stats': (price_stats, '历史价格分组统计，比较不同项目/年份/文件/规格/阶段的单价。参数：q 必填，group_by=project|year|file|unit|item|stage，其余同 search_prices。'),
    'get_record': (get_record, '一条价格记录的完整信息：原表列、同表上下相邻行、原件位置。参数：id（如 NATIVE:uuid）。'),
    'similar_cases': (similar_cases, '用工程需求描述找相似历史案例（本地语义模型，跨全部价格资料，按工序分组）。参数：description 必填，limit。'),
    'search_files': (search_files, '在资料台账中按文件名/路径找原件（合同、报价、结算、图纸等）。参数：q 必填，kind=excel|word|pdf，limit。'),
    'search_documents': (search_documents, '在原件正文中全文检索条款和段落（合同条款、付款方式、质保、工艺做法、报价说明、清单行等），不必知道文件名。参数：q 必填（空格分隔多个词须同时命中，可加项目或供应商名缩小范围），kind=excel|word|pdf，limit≤20。返回段落原文、文件路径、位置（页、工作表行、字符位置）和继续阅读用的 read_file_args。'),
    'read_file': (read_file, '读取原件文字：Word 全文、Excel 指定工作表的行、PDF 文字层（不做 OCR）。参数：path 必填（search_files 返回的完整路径），Excel 用 sheet、start（起始行）、rows；PDF 用 start（起始页）、pages；Word 用 start（起始字符）。'),
    'contracts': (contracts, '查合同：合同台账、框架协议版本及单价状态、从合同文件识别出的合同线索（供应商、编号、金额、日期候选）。参数：q 必填（编号、名称、供应商或项目）。'),
    'suppliers': (suppliers, '查供应商：已核实合同及按年金额、从合同资料归集的历史合同（项目、日期、金额候选、原件文件夹、历史报价）、页面链接。参数：q 必填（供应商名称或其中一段），year_from 可选（如近三年填 今年-2）。'),
    'supplier_projects': (supplier_projects, '按合同名称或文件夹关键词找参与过的供应商，如“办公楼 装修”“卫生间”。参数：q 必填（空格分隔多个词须同时命中）。'),
    'supplier_insight': (supplier_insight, '供应商驾驶舱分析：合作排名、合作集中度（HHI、前N家占比）、风险与异常提示（集中度、合作中断或骤增、同名清单报价差异）、地域分布、年度趋势、业务线结构、多家供应商同名清单比价、单个供应商合作历史。参数：q 必填，用一句中文描述问题（可含供应商名、年份、业务线、清单名称）。返回程序计算的结论、表格和原始记录链接；合同文本金额未经核实，不得与正式金额相加。'),
    'find_anomalies': (find_anomalies, '检查一类价格的异常：金额不符、跨文件重复、偏离同名项中位数 3 倍以上。参数同 search_prices。'),
    'review_status': (review_status, '审核和入库状态：Excel 解析状态、已发布价格数、价格批次、合同/供应商确认情况。参数：q 可选。'),
    'database_schema': (database_schema, '列出业务数据库的表和字段，供 sql_query 使用。参数：q 可选（表名关键词）。'),
    'sql_query': (sql_query, '对业务数据库执行一条只读 SELECT（SQLite 语法），最多返回 200 行。用于其他工具覆盖不到的统计和关联。参数：sql。'),
    'my_quotes': (my_quotes, '当前用户的工程报价及其清单。参数：q 可选。'),
}


def run(name, ctx, args):
    from backend.workbench import document_access
    if document_access.enabled():
        if not document_access.fresh(ctx['actor']):
            raise ToolError('账号已停用')
        revision = document_access.fingerprint(ctx['actor'])
        if ctx.get('document_rights') and ctx['document_rights'] != revision:
            raise ToolError('资料授权已变化，请重新查询')
        if not document_access.is_admin(ctx['actor']) and name in ('contracts','suppliers','supplier_projects'):
            from backend.workbench.document_business import scoped_tool
            document_access.audit(ctx['actor'],'ai_tool',tool=name)
            return scoped_tool(ctx['actor'],name,args)
        if not document_access.is_admin(ctx['actor']) and name not in ('search_prices','price_stats','get_record','similar_cases','search_files','search_documents','read_file','supplier_insight'):
            raise ToolError('该聚合工具尚不支持限定资料范围')
        document_access.audit(ctx['actor'],'ai_tool',tool=name)
    if name not in TOOLS:
        raise ToolError('没有这个工具：' + str(name))
    if not isinstance(args, dict):
        raise ToolError('参数应为对象')
    if name == 'sql_query' and not ctx['can_sql']:
        raise ToolError('当前账号不能直接查询数据库')
    return TOOLS[name][0](ctx, args)

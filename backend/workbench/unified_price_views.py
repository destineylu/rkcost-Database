import hashlib
import io
from pathlib import Path
from urllib.parse import urlencode
from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.core.paginator import Paginator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_GET, require_http_methods
from backend.core.models import (NativeExcelSource, NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence,
    ExcelPriceIntake, MachinePriceIntake, PriceEvidenceRelation, PricePublication, ExcelIntegrationRun)
from backend.ingestion.unified_prices import unified_queryset, line_query, line_spec, FIELDS
from backend.ingestion.native_excel_integration import ingest_source, VERSION

READ_PERMS = ('core.view_nativeexcelpricecandidate', 'core.view_nativeexcelpartialpriceevidence',
              'core.view_excelpriceintake', 'core.view_machinepriceintake')


def pdf_scope(request):
    if getattr(settings, 'WORKBENCH_MODE', 'demo') != 'registry':
        return []
    from .machine_catalog_views import scoped_sources
    from django.core.exceptions import PermissionDenied
    try:
        return scoped_sources(request)
    except PermissionDenied:
        return []


def quote_target(request):
    """The quote being priced and, when choosing for one bill line, that line."""
    if not request.GET.get('quote'):
        return None, None
    from backend.quotation.services import owned
    from backend.ingestion.storage import IngestionError
    from django.core.exceptions import ValidationError
    try:
        quote = owned(request.user, request.GET['quote'])
        target = quote.lines.filter(pk=request.GET['replace'], origin='manual').first() if request.GET.get('replace') else None
    except (IngestionError, ValidationError):
        raise Http404
    if request.GET.get('replace') and target is None:
        raise Http404
    return quote, target


def line_filters(quote, target):
    """Conditions carried over from a bill line. Name and unit filter; the specification only ranks,
    because the wording of one bill would otherwise leave little beyond that same bill's contract."""
    data = target.reference_snapshot
    params = {'quote': str(quote.pk), 'replace': str(target.pk), 'q': line_query(data.get('name', '')), 'unit': data.get('unit', '')}
    prefer = line_spec(data.get('specification', ''))
    return {**params, 'prefer': prefer} if prefer else params


def published_native_ids():
    return {str(value) for value in PricePublication.objects.filter(approved_scope__simulation_only=False)
            .values_list('price__source_snapshot__native_id', flat=True) if value}


def pricing_block(row):
    """Why a record cannot go into a quote; the record itself stays visible."""
    from backend.quotation.services import manual_rate
    from backend.ingestion.storage import IngestionError
    if row['kind'] == 'PDF':
        return '仅供追溯，不能组价'
    try:
        manual_rate(row['rate'] or '')
    except IngestionError:
        return '无有效单价'
    return '' if str(row['unit_value'] or '').strip() else '缺计量单位'


def workbook_bytes(rows, headings):
    from scripts.ingest_native_reorganized_excel import load_workbook
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    wb = Workbook(); ws = wb.active; ws.title = '待核价格参考'
    ws.append(headings)
    for row in rows:
        ws.append([ILLEGAL_CHARACTERS_RE.sub(lambda m: f'\\u{ord(m[0]):04x}', str(v)[:32000]) if v is not None else '' for v in row])
        for c in ws[ws.max_row]:
            # Raw workbook text must never become executable spreadsheet formulas.
            c.data_type = 's'
    for c in ws[1]:
        c.font = Font(color='FFFFFF', bold=True); c.fill = PatternFill('solid', fgColor='17365D')
    ws.freeze_panes = 'A2'; ws.auto_filter.ref = ws.dimensions
    for i in range(1, len(headings) + 1):
        ws.column_dimensions[get_column_letter(i)].width = 24
    buffer = io.BytesIO(); wb.save(buffer); return buffer.getvalue()


@require_GET
@login_required
@permission_required(READ_PERMS, raise_exception=True)
def search(request):
    allowed = pdf_scope(request)
    quote, target = quote_target(request)
    if target is not None and request.GET.get('auto'):
        return redirect(request.path + '?' + urlencode(line_filters(quote, target)))
    qs = unified_queryset(request.GET, allowed_pdf=allowed)
    if request.GET.get('export') == 'xlsx':
        response = HttpResponse(workbook_bytes(([r[k] for k in FIELDS] for r in qs.iterator(chunk_size=500)), FIELDS),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        response['Content-Disposition'] = 'attachment; filename="unapproved-price-reference.xlsx"'
        return response
    page = Paginator(qs, 40).get_page(request.GET.get('page'))
    import uuid
    page.object_list = [{**r, 'item_id': str(uuid.UUID(r['item_id']))} for r in page.object_list]
    # Which searched words are missing from the row's own name/spec (found only via the source)?
    from backend.ingestion.unified_prices import term_variants, query_terms
    terms = query_terms(request.GET.get('q', ''))
    basis = {'own': 0, 'source_only': 0}
    if terms:
        for row in qs.iterator(chunk_size=2000):
            basis['source_only' if row['basis'] else 'own'] += 1
        for row in page.object_list:
            own = (row['item'] + ' ' + row['spec']).casefold()
            row['missing_terms'] = [t for t in terms if not any(v.casefold() in own for v in term_variants(t))]
    published = published_native_ids()
    for row in page.object_list:
        row['published'] = row['item_id'] in published
        row['blocked'] = pricing_block(row) if quote else ''
    target_view = None
    if target is not None:
        ordered = list(quote.lines.order_by('created_at', 'id').values_list('id', flat=True))
        target_view = {'number': ordered.index(target.id) + 1, 'quantity': target.quantity, **target.reference_snapshot}
        prefer = request.GET.get('prefer', '')
        if prefer and not request.GET.get('spec'):
            narrowed = {k: v for k, v in request.GET.dict().items() if k != 'page'}
            narrowed['spec'] = prefer
            target_view['spec_matches'] = unified_queryset(narrowed, allowed_pdf=allowed).count()
            target_view['spec_url'] = '?' + urlencode(narrowed)
    from . import document_access
    if document_access.enabled() and not document_access.is_admin(request.user):
        return render(request,'workbench/unified_prices.html',{'nav':'unified_prices','page':page,'target':target_view,
            'stats':{},'links':0,'filters':request.GET,'quote':quote,'basis':basis,'reference_request_key':uuid.uuid4(),
            'replace_line':request.GET.get('replace','')})
    return render(request, 'workbench/unified_prices.html', {'nav': 'unified_prices', 'page': page, 'target': target_view,
        'stats': {'native': NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').count(),
            'partial': NativeExcelPartialPriceEvidence.objects.exclude(id__in=PriceEvidenceRelation.objects.filter(
                left_kind='PARTIAL', relation='EXACT_DUPLICATE').values('left_key')).count(),
            'partial_raw': NativeExcelPartialPriceEvidence.objects.count(), 'old': ExcelPriceIntake.objects.count(),
            'pdf': (MachinePriceIntake.objects.all() if allowed is None else MachinePriceIntake.objects.filter(source_sha256__in=allowed)).count(),
            'published': PricePublication.objects.count()},
        'links': PriceEvidenceRelation.objects.count(), 'filters': request.GET,'quote':quote,'basis': basis,
        'reference_request_key':uuid.uuid4(),'replace_line':request.GET.get('replace','')})


@require_GET
@login_required
@permission_required(READ_PERMS, raise_exception=True)
def relations(request, kind, item_id):
    models = {'NATIVE': NativeExcelPriceCandidate, 'PARTIAL': NativeExcelPartialPriceEvidence,
              'EXCEL': ExcelPriceIntake, 'PDF': MachinePriceIntake}
    if kind not in models:
        raise Http404
    record = get_object_or_404(models[kind], pk=item_id)
    allowed = pdf_scope(request)
    if kind == 'PDF' and allowed is not None and record.source_sha256 not in allowed:
        raise Http404
    keys = [str(record.pk), record.pk.hex]
    from django.db.models import Q
    qs = PriceEvidenceRelation.objects.filter(Q(left_kind=kind, left_key__in=keys) | Q(right_kind=kind, right_key__in=keys))
    if allowed is not None:
        qs = qs.exclude(left_kind='PDF').union(qs.filter(left_kind='PDF', basis__pdf_sha256__in=allowed))
    source = getattr(record, 'source', None)
    source_links = PriceEvidenceRelation.objects.filter(left_kind='FILE', left_key=source.relative_path) if source else []
    associations=[]
    if request.user.has_perm('suppliers.view_supplier'):
        from backend.suppliers.models import SupplierQuoteSource
        from backend.suppliers.services import scoped_suppliers
        key='NATIVE:'+str(source.pk) if source else 'PDF:'+record.source_sha256 if kind=='PDF' else record.source_id
        associations=SupplierQuoteSource.objects.filter(excel_source_id=key,supplier__in=scoped_suppliers(request.user)).select_related('supplier','contract','project')
    from . import document_access as access
    if access.enabled() and not access.is_admin(request.user):
        from .business_scope import ledger_ids,complete_suppliers
        from backend.ingestion.unified_prices import unified_queryset
        from backend.core.models import SourceOccurrence
        permitted={(access.canonical_path(o.original_path),o.asset.sha256) for o in access.Policy(request.user).occurrences('copy')}
        cache={}
        def endpoint(code,key):
            identity=(code,str(key))
            if identity in cache:return cache[identity]
            ok=False
            if code in models:
                try:ok=unified_queryset({'kind':code,'record':str(key),'include_pdf':'yes'},actor=request.user).exists()
                except (ValidationError,ValueError,TypeError):ok=False
            elif code=='FILE':
                files=list(NativeExcelSource.objects.filter(relative_path=key))
                if files:
                    ok=all((access.canonical_path(Path(f.original_root)/f.relative_path),f.source_sha256) in permitted for f in files)
                else:
                    candidates=list(SourceOccurrence.objects.filter(original_path=key).select_related('asset'))
                    ok=bool(candidates) and all((access.canonical_path(o.original_path),o.asset.sha256) in permitted for o in candidates)
            cache[identity]=ok
            return ok
        qs=[r for r in qs if endpoint(r.left_kind,r.left_key) and endpoint(r.right_kind,r.right_key)]
        source_links=[r for r in source_links if endpoint(r.left_kind,r.left_key) and endpoint(r.right_kind,r.right_key)]
        if request.user.has_perm('suppliers.view_supplier'):
            associations=associations.filter(Q(contract_id__in=ledger_ids(request.user))|
                Q(contract__isnull=True,project__isnull=True,supplier__in=complete_suppliers(request.user)))
        access.audit(request.user,'price_relations',kind=kind,record=str(item_id),visible_relations=len(qs))
    return render(request, 'workbench/unified_relations.html', {'record': record, 'kind': kind, 'relations': qs,
        'source': source, 'source_links': source_links, 'nav': 'unified_prices','associations':associations})


def save_price_files(request, files, batch_limit, file_mb):
    """Saves, parses and dedupes uploaded price workbooks; rows stay unapproved history records."""
    results = []
    if not files or len(files) > batch_limit:
        results.append({'name': '', 'status': f'请每批上传1至{batch_limit}份Excel。'})
    else:
        root = Path(settings.WORKBENCH_ROOT) / 'native-uploads'
        root.mkdir(exist_ok=True, parents=True)
        project = request.POST.get('project', '').strip()[:500]
        stage = request.POST.get('stage', 'OTHER')
        if stage not in ('OTHER', 'CONTRACT_ATTACHMENT', 'SUPPLEMENT', 'SETTLEMENT', 'QUOTATION', 'BUDGET', 'BID_SUBMISSION', 'TENDER_BASE'):
            stage = 'OTHER'
        for uploaded in files:
            suffix = Path(uploaded.name).suffix.lower()
            if suffix not in ('.xlsx', '.xlsm', '.xls') or uploaded.size > file_mb * 1024 * 1024:
                results.append({'name': uploaded.name, 'status': f'格式不支持或文件超过{file_mb}MB。'}); continue
            temporary = root / (__import__('uuid').uuid4().hex + '.upload')
            try:
                h = hashlib.sha256()
                with temporary.open('xb') as stream:
                    for chunk in uploaded.chunks():
                        h.update(chunk); stream.write(chunk)
                sha = h.hexdigest(); path = root / (sha + suffix)
                if path.exists():
                    from scripts.ingest_native_reorganized_excel import sha_file
                    if sha_file(path) != sha:
                        raise ValueError('已存文件哈希异常，保留并隔离')
                    temporary.unlink()
                else:
                    temporary.replace(path)
                # Identical bytes under different business contexts remain separate receipts.
                context = project + '|' + stage + '|' + request.POST.get('supplier', '')[:200] + '|' + request.POST.get('contract', '')[:200]
                key = hashlib.sha256(('UPLOAD|' + sha + '|' + context).encode()).hexdigest()
                content_matches = list(NativeExcelSource.objects.filter(source_sha256=sha).values_list('id', flat=True))
                source, created = NativeExcelSource.objects.get_or_create(source_key=key, defaults={
                    'relative_path': path.name, 'original_root': str(root), 'source_sha256': sha, 'size_bytes': uploaded.size,
                    'document_stage_candidate': stage, 'project_group_candidate': project or '上传项目待确认',
                    'contract_codes_candidate': request.POST.get('contract', '')[:200], 'business_directory': '上传资料',
                    'building_hint': 'UNKNOWN', 'parser_version': VERSION, 'parsing_state': 'REGISTERED',
                    'findings': {'original_filename': uploaded.name, 'supplier_candidate': request.POST.get('supplier', '')[:200],
                                 'uploaded_by': request.user.pk, 'unapproved': True}})
                run = ingest_source(source, retry=bool(request.POST.get('retry')))
                for matched_id in content_matches:
                    if matched_id == source.pk:
                        continue
                    key_value = hashlib.sha256(('UPLOAD_HASH|' + str(source.pk) + '|' + str(matched_id)).encode()).hexdigest()
                    PriceEvidenceRelation.objects.get_or_create(relation_key=key_value, defaults={
                        'left_kind': 'SOURCE', 'left_key': source.pk.hex, 'right_kind': 'SOURCE', 'right_key': matched_id.hex,
                        'relation': 'IDENTICAL_FILE_CONTENT', 'confidence': __import__('decimal').Decimal('1.0000'),
                        'basis': {'sha256': sha, 'business_identity_confirmed': False}, 'rule_version': VERSION})
                results.append({'name': uploaded.name, 'status': run.status, 'complete': run.complete_rows,
                                'partial': run.partial_rows, 'duplicate': not created, 'source': source,
                                'content_duplicates': len(content_matches)})
            except Exception as exc:
                results.append({'name': uploaded.name, 'status': '待核异常：' + str(exc)[:180]})
            finally:
                temporary.unlink(missing_ok=True)
    return results


@require_http_methods(['GET', 'POST'])
@login_required
@permission_required(('core.add_nativeexcelsource', 'core.add_nativeexcelpricecandidate',
                      'core.add_nativeexcelpartialpriceevidence'), raise_exception=True)
def upload(request):
    from .runtime_config import current
    config=current();batch_limit=config.get('upload_batch_limit',30);file_mb=config.get('upload_file_mb',40)
    results = []
    if request.method == 'POST':
        results = save_price_files(request, request.FILES.getlist('files'), batch_limit, file_mb)
    return render(request, 'workbench/native_upload.html', {'nav': 'unified_prices', 'results': results,'batch_limit':batch_limit,'file_mb':file_mb})

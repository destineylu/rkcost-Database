import hashlib
import io
import re
from pathlib import Path
from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_GET, require_http_methods
from backend.core.models import (NativeExcelSource, NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence,
    ExcelPriceIntake, MachinePriceIntake, PriceEvidenceRelation, PricePublication, ExcelIntegrationRun)
from backend.ingestion.unified_prices import unified_queryset, FIELDS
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
    from backend.ingestion.unified_prices import term_variants
    terms = [t for t in re.split(r'[\s,，、;；。]+', request.GET.get('q', '').strip()[:150]) if t][:6]
    basis = {'own': 0, 'source_only': 0}
    if terms:
        for row in qs.iterator(chunk_size=2000):
            basis['source_only' if row['basis'] else 'own'] += 1
        for row in page.object_list:
            own = (row['item'] + ' ' + row['spec']).casefold()
            row['missing_terms'] = [t for t in terms if not any(v.casefold() in own for v in term_variants(t))]
    quote=None
    if request.GET.get('quote'):
        from backend.quotation.services import owned
        from backend.ingestion.storage import IngestionError
        from django.core.exceptions import ValidationError
        try:quote=owned(request.user,request.GET['quote'])
        except (IngestionError,ValidationError):raise Http404
    return render(request, 'workbench/unified_prices.html', {'nav': 'unified_prices', 'page': page,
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
    return render(request, 'workbench/unified_relations.html', {'record': record, 'kind': kind, 'relations': qs,
        'source': source, 'source_links': source_links, 'nav': 'unified_prices','associations':associations})


@require_http_methods(['GET', 'POST'])
@login_required
@permission_required(('core.add_nativeexcelsource', 'core.add_nativeexcelpricecandidate',
                      'core.add_nativeexcelpartialpriceevidence'), raise_exception=True)
def upload(request):
    from .runtime_config import current
    config=current();batch_limit=config.get('upload_batch_limit',30);file_mb=config.get('upload_file_mb',40)
    results = []
    if request.method == 'POST':
        files = request.FILES.getlist('files')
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
    return render(request, 'workbench/native_upload.html', {'nav': 'unified_prices', 'results': results,'batch_limit':batch_limit,'file_mb':file_mb})

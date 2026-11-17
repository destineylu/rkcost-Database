"""Read-only preview of the original worksheet behind one price record, and the original file.

The file is located through the project copy of the source folders and its SHA-256 must equal
the value stored with the record before anything is shown or downloaded.
"""
import hashlib
from pathlib import Path
from django.conf import settings
from django.contrib.auth.decorators import login_required, permission_required
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET
from backend.core.models import NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence, ExcelPriceIntake
from backend.ingestion.source_paths import local_original, PROJECT_ROOT, SOURCE_HOME
from .unified_price_views import READ_PERMS

HEADER_ROWS = 8
WINDOW = 8
MAX_COLUMNS = 14


def located(kind, item_id):
    """(record, path, sha256, worksheet, row) for an Excel-backed price record."""
    if kind in ('NATIVE', 'PARTIAL'):
        model = NativeExcelPriceCandidate if kind == 'NATIVE' else NativeExcelPartialPriceEvidence
        record = get_object_or_404(model.objects.select_related('source'), pk=item_id)
        source = record.source
        path = local_original(Path(source.original_root) / source.relative_path)
        return record, path, source.source_sha256, record.worksheet, record.source_row
    if kind == 'EXCEL':
        record = get_object_or_404(ExcelPriceIntake, pk=item_id)
        path = local_original(record.source_path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return record, path, record.source_sha256, record.worksheet, record.original_row
    raise Http404


def verified(path, sha):
    try:
        resolved = path.resolve()
    except OSError:
        raise Http404
    roots = [SOURCE_HOME.resolve(), Path(settings.WORKBENCH_ROOT).resolve()] + [Path(p).resolve() for p in getattr(settings, 'DOCUMENT_SOURCE_READ_ROOTS', ())]
    if not any(resolved.is_relative_to(root) for root in roots) or not resolved.is_file():
        raise Http404('原件不存在或不在受控资料目录')
    with resolved.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != sha:
            raise Http404('原件内容与入库指纹不一致，停止读取')
    return resolved


def sheet_rows(path, worksheet, target):
    from scripts.ingest_native_reorganized_excel import iter_workbook, text
    wanted = set(range(1, HEADER_ROWS + 1)) | set(range(max(1, target - WINDOW), target + WINDOW + 1))
    # Standard reader limits apply to the declared sheet size; reading stops right after the window.
    for name, stream, error in iter_workbook(path):
        if name != worksheet:
            continue
        if error or stream is None:
            raise Http404('工作表无法读取')
        rows = []
        try:
            for row_id, values in stream:
                if row_id in wanted:
                    rows.append((row_id, [text(v) for v in values][:MAX_COLUMNS]))
                if row_id > target + WINDOW:
                    break
        except RuntimeError:
            pass
        width = max((len(cells) for _, cells in rows), default=0)
        return [(row_id, (cells + [''] * width)[:width]) for row_id, cells in rows], width
    raise Http404('原件中找不到该工作表')


@require_GET
@login_required
@permission_required(READ_PERMS, raise_exception=True)
def preview(request, kind, item_id):
    record, path, sha, worksheet, target = located(kind, item_id)
    path = verified(path, sha)
    rows, width = sheet_rows(path, worksheet, int(target))
    columns = [chr(65 + i) for i in range(width)]
    return render(request, 'workbench/source_preview.html', {
        'record': record, 'kind': kind, 'filename': path.name, 'folder': str(path.parent.relative_to(PROJECT_ROOT) if path.is_relative_to(PROJECT_ROOT) else path.parent),
        'worksheet': worksheet, 'target': int(target), 'rows': rows, 'columns': columns, 'sha': sha,
        'gap_after': HEADER_ROWS, 'nav': 'unified_prices'})


@require_GET
@login_required
@permission_required(READ_PERMS, raise_exception=True)
def download(request, kind, item_id):
    _, path, sha, _, _ = located(kind, item_id)
    path = verified(path, sha)
    return FileResponse(path.open('rb'), as_attachment=True, filename=path.name)

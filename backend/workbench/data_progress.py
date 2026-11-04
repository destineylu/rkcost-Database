"""Read-only projections of existing records; no parallel progress store."""
from collections import Counter, defaultdict
from pathlib import Path
from django.db.models import Count
from django.urls import reverse
from backend.core.models import (NativeExcelSource, NativeExcelPriceCandidate,
    NativeExcelPartialPriceEvidence, ExcelPriceIntake, MachinePriceIntake, SourceOccurrence, ExcelIntegrationRun)
from .review_queue import technical_summary


# Stable opaque row id: access is checked again on every open request.
def file_key(row):
    import hashlib
    path, sha = source_identity(row['path'], row['sha256'])
    return hashlib.sha256((path + '\0' + sha).encode('utf-8')).hexdigest()


def display_path(row):
    from backend.ingestion.source_paths import local_original, PROJECT_ROOT
    path = local_original(row['path'])
    return str(path if path.is_absolute() else PROJECT_ROOT / path)


OPENABLE_SUFFIXES = frozenset({
    '.pdf', '.xls', '.xlsx', '.xlsm', '.doc', '.docx', '.rtf',
    '.png', '.jpg', '.jpeg', '.dwg', '.dxf', '.zip', '.rar', '.7z',
    '.gbq6', '.gbq7', '.eml', '.msg',
})


def source_identity(path, sha):
    """Match stored relative/legacy/current spellings without merging distinct paths."""
    from backend.ingestion.source_paths import local_original, PROJECT_ROOT
    path = local_original(path)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    import os
    return (os.path.abspath(os.path.normpath(str(path))).casefold(), sha)


def ledger_rows(actor):
    import json
    import hashlib
    from functools import lru_cache
    from django.conf import settings
    from backend.catalog.policy import fresh_actor
    from backend.core.models import SourceGrant
    from backend.ingestion.completion import receipt_kind
    actor = fresh_actor(actor)
    if actor is None:
        return []
    unrestricted = actor.is_superuser
    # The same original path appears in coverage, occurrences, integration runs
    # and the source ledger. Normalize it once per request, never cache grants
    # or permissions across requests (revocations must take effect immediately).
    normalized = lru_cache(maxsize=None)(source_identity)
    allowed = set() if unrestricted else {
        normalized(path, sha) for path, sha in SourceGrant.objects.filter(
            user=actor, revoked_at__isnull=True).values_list(
                'occurrence__original_path', 'occurrence__asset__sha256')
    }
    if not unrestricted and not allowed:
        return []
    allowed_shas = {sha for path, sha in allowed}
    visible = lambda key: unrestricted or key in allowed
    # Existing coverage receipt is the only store of the historical human/technical
    # classifications. Reuse it read-only; do not invent statuses or migrate records.
    coverage = Path(settings.WORKBENCH_ROOT) / 'data-completion' / 'main-coverage.json'
    rows = {}
    if coverage.exists():
        for record in json.loads(coverage.read_text(encoding='utf8')):
            key = normalized(record['path'], record['sha256'])
            if visible(key):
                rows[key] = dict(record, registration_basis='coverage')
    def register(path, sha, suffix):
        key = normalized(path, sha)
        if not visible(key):
            return None
        if key not in rows:
            rows[key] = dict(path=path, sha256=sha, suffix=suffix.lower(), registry_present=True,
                             technical_status=receipt_kind(suffix.lower()), registration_basis='database')
        return rows[key]
    occurrences = SourceOccurrence.objects.select_related('asset')
    native_sources = NativeExcelSource.objects.all()
    legacy = ExcelPriceIntake.objects.all()
    if not unrestricted:
        occurrences = occurrences.filter(sourcegrant__user=actor, sourcegrant__revoked_at__isnull=True)
        native_sources = native_sources.filter(source_sha256__in=allowed_shas)
        legacy = legacy.filter(source_sha256__in=allowed_shas)
    for source in occurrences:
        register(source.original_path, source.asset.sha256, Path(source.original_path).suffix)
    sources = defaultdict(list)
    runs = {}
    for run in ExcelIntegrationRun.objects.order_by('-updated_at'):
        runs.setdefault(run.source_id, run)
    for source in native_sources.order_by('relative_path'):
        path = str(Path(source.original_root) / source.relative_path)
        row = register(path, source.source_sha256, Path(path).suffix)
        if row is None:
            continue
        sources[source.source_sha256].append(str(source.pk))
        run = runs.get(source.pk)
        row['extraction_state'] = run.status if run else source.parsing_state
        if run and run.findings.get('error'):
            row['extraction_error'] = str(run.findings['error'])[:300]
    for record in legacy.values('source_path', 'source_sha256').distinct():
        register(record['source_path'], record['source_sha256'], Path(record['source_path']).suffix)
    shas = {r['sha256'] for r in rows.values()}
    counts = []
    for model, field in ((NativeExcelPriceCandidate, 'source__source_sha256'),
                         (NativeExcelPartialPriceEvidence, 'source__source_sha256'),
                         (ExcelPriceIntake, 'source_sha256'), (MachinePriceIntake, 'source_sha256')):
        qs = model.objects.filter(**{field+'__in': shas})
        if model is NativeExcelPriceCandidate:
            qs = qs.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
        counts.append({r[field]: r['n'] for r in qs.values(field).annotate(n=Count('pk'))})
    for row in rows.values():
        full, partial, old, pdf = [c.get(row['sha256'], 0) for c in counts]
        # Current counts update independently of the preserved review disposition.
        row.update(native_complete_rows=full, partial_rows=partial, legacy_excel_rows=old,
                   pdf_rows=pdf, native_source_ids=sources[row['sha256']])
        if row['technical_status'] == 'EXCEL_PRICE_EXTRACTION_OR_EXISTING_LINK':
            row['technical_status'] = ('EXTRACTED_PENDING_BUSINESS_REVIEW' if full or partial or old
                                       else 'REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW')
    for (normalized_path, sha), row in rows.items():
        row['display_path'] = display_path(row)
        # Identity was already canonicalized when the row entered this dict.
        # Rehash the same bytes used by file_key() without walking the Windows
        # filesystem path a third time. The opaque key remains unchanged.
        row['file_key'] = hashlib.sha256((normalized_path + '\0' + sha).encode('utf-8')).hexdigest()
        row['can_open_locally'] = row['suffix'].lower() in OPENABLE_SUFFIXES
    # Descriptive source files first; machine-generated hash filenames remain searchable.
    import re
    return sorted(rows.values(), key=lambda r: (
        bool(re.fullmatch(r'[0-9a-f]{64}', Path(r['display_path']).stem.casefold())),
        r['display_path'].casefold()))


def navigation_ledger_rows(actor):
    """Briefly reuse the read-only admin ledger while navigating GET pages.

    Restricted users and all file-open authorization paths always use fresh
    ledger_rows so SourceGrant revocations cannot be delayed by caching.
    DB/WAL and immutable coverage-file signatures invalidate on normal writes.
    """
    import hashlib
    from django.conf import settings
    from django.core.cache import cache
    from backend.catalog.policy import fresh_actor
    actual = fresh_actor(actor)
    if actual is None or not actual.is_superuser:
        return ledger_rows(actor)
    db = Path(settings.DATABASES['default']['NAME'])
    coverage = Path(settings.WORKBENCH_ROOT) / 'data-completion' / 'main-coverage.json'
    def stamp(path):
        try:
            info = path.stat()
            return (info.st_mtime_ns, info.st_size)
        except OSError:
            return (0, 0)
    evidence = (str(db.resolve()), stamp(db), stamp(Path(str(db) + '-wal')),
                str(coverage.resolve()), stamp(coverage), actual.pk)
    key = 'rk-navigation-ledger-v1:' + hashlib.sha256(repr(evidence).encode()).hexdigest()
    rows = cache.get(key)
    if rows is None:
        rows = ledger_rows(actual)
        cache.set(key, rows, timeout=30)
    return [dict(row) for row in rows]


def overview(request):
    actor = request.user
    from backend.pricing.contract_release import confirmed_native_prices
    from backend.analysis.indicators import accessible
    from backend.settlement import services as settlement
    from backend.suppliers.models import SupplierContract, BusinessMasterCandidate
    from backend.suppliers.master_data import latest
    from backend.suppliers.services import scoped_suppliers
    from .business_views import contract_queryset, work_queryset
    from .review_queue import batch_queue
    from .home_data import my_todos, is_simulated_contract
    rows = ledger_rows(actor)
    source_ids = {sid for r in rows for sid in r['native_source_ids']}
    native_sources = NativeExcelSource.objects.all()
    full = NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
    partial = NativeExcelPartialPriceEvidence.objects.all()
    if not actor.is_superuser:
        native_sources = native_sources.filter(pk__in=source_ids)
        full = full.filter(source_id__in=source_ids)
        partial = partial.filter(source_id__in=source_ids)
    technical = technical_summary(full.select_related('technical_resolution'))
    excel = [r for r in rows if r['suffix'] in ('.xls', '.xlsx', '.xlsm')]
    data = {'既有覆盖台账（路径数）': sum(r['registration_basis'] == 'coverage' for r in rows),
            '数据库补充登记（路径数）': sum(r['registration_basis'] == 'database' for r in rows),
            '已登记Excel文件（路径数）': len(excel),
            'Excel去重内容（SHA256数）': len({r['sha256'] for r in excel}),
            '原生Excel来源记录（条）': native_sources.count(), '已提取完整价格候选（行）': full.count(),
            '技术校验通过（行）': technical['clean'], '待处理技术异常（行）': technical['exceptions'],
            '独立单价及不完整价格证据（行）': partial.count(),
            '原生Excel有提取记录（文件内容数）': len(set(full.values_list('source__source_sha256', flat=True)) | set(partial.values_list('source__source_sha256', flat=True)))}
    from .unified_price_views import pdf_scope
    allowed = pdf_scope(request)
    pdf = MachinePriceIntake.objects.all()
    if allowed is not None: pdf = pdf.filter(source_sha256__in=allowed)
    if not actor.is_superuser:
        pdf = pdf.filter(source_sha256__in={r['sha256'] for r in rows})
    data['历史PDF候选归档（行）'] = pdf.count()
    published = confirmed_native_prices(actor, limit=100000, include_simulation=False)
    business = {'当前可用正式原生价格（行）': published['matched_count']}
    todos = []
    def todo(label, count, name, query=''):
        if count: todos.append({'title': label, 'what': f'{count} 项待处理', 'url': reverse(name)+query})
    if actor.has_perm('suppliers.view_supplier'):
        ledgers = SupplierContract.objects.filter(record_state='verified', supplier__in=scoped_suppliers(actor))
        business.update({'已确认主合同（份）': ledgers.count(), '已确认合同涉及供应商（家）': ledgers.values('supplier_id').distinct().count()})
    if actor.has_perm('suppliers.review_business_master'):
        pending = 0
        for candidate in BusinessMasterCandidate.objects.filter(kind='contract'):
            decision = latest(candidate)
            if decision is None or decision.outcome != 'confirmed':
                pending += 1
        todo('合同及供应商确权', pending, 'workbench:business_master_index', '?kind=contract')
    workstates = Counter(); settlementstates = Counter()
    if actor.has_perm('core.view_business_settlement'):
        contracts = [c for c in contract_queryset(actor) if not is_simulated_contract(c)]
        queue = batch_queue(actor, contract_queryset(actor).filter(pk__in=[c.pk for c in contracts]), '')
        business['当前账号可处理价格批次（批）'] = len(queue)
        business['可见合同版本（个）'] = len(contracts)
        framework = [c for c in contracts if c.cluster.kind == 'framework']
        business['可见框架协议版本（个）'] = len(framework)
        business['框架协议已发布单价（行）'] = sum(1 for r in published['records'] if r['contract_version_id'] in {str(c.pk) for c in framework})
        todo('价格批次审核与发布', len(queue), 'workbench:integration_reviews')
        pending = [c for c in contracts if c.authority_state != 'confirmed' or not c.applicability_confirmed]
        if actor.has_perm('core.confirm_contract_authority'):
            todos.extend({'title': c.name, 'what': '合同或协议身份、适用范围待确认', 'url': reverse('workbench:business_contract', args=[c.pk])} for c in pending)
        for w in work_queryset(actor):
            if not w.source_snapshot.get('simulated_business'): workstates[settlement.state('work_order', w.pk)] += 1
        for d in settlement.authorized_drafts(actor):
            if not d.snapshot.get('simulated_business'): settlementstates[settlement.state('settlement', d.pk)] += 1
        business['已批准正式造价指标（个）'] = len(accessible(actor, confirmed_only=True))
        for t in my_todos(actor):
            if t['url_name'] != 'workbench:business_price_batch':
                todos.append({**t, 'url': reverse(t['url_name'], args=[t['arg']])})
    todo('技术异常回查', technical['exceptions'], 'workbench:integration_reviews', '?mode=exceptions')
    return dict(data_stats=data, business_stats=business, workstates=dict(workstates),
                settlementstates=dict(settlementstates), todos=todos)

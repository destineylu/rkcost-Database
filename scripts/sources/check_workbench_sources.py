"""Workbench checks of original-file access with real data (read-only GETs; anything written is rolled back).

Run with the 8899 settings (backend.settings_ui_preview) for the live preview, or backend.settings_source_rehearsal
for the cleaned mirror. Checks: every 资料检索 ledger row resolves to its file with the recorded SHA-256 (what 打开原件
does before handing the file to the Windows desktop helper), supplier/history/amount pages, the amount evidence
of every contract, Excel price source previews and downloads, quotations, and the AI file tools.

Usage: python scripts/sources/check_workbench_sources.py <settings module> <output json> [<cleanup_candidates.csv>]
"""
import csv, json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ['DJANGO_SETTINGS_MODULE'] = sys.argv[1]
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404
from django.test import Client
from django.test.utils import setup_test_environment

setup_test_environment()
from backend.ingestion.source_paths import SOURCE_HOME, local_original
from backend.workbench.data_progress import ledger_rows
from backend.workbench.source_preview_views import verified

candidates = set()
if len(sys.argv) > 3:
    candidates = {r['relative_path'].casefold() for r in csv.DictReader(open(sys.argv[3], encoding='utf-8-sig'))}
OLD = '\\融科\\融科\\'


def is_candidate(path):
    text = str(path).replace('/', '\\')
    i = text.find(OLD)
    return i >= 0 and text[i + len(OLD):].replace('\\', '/').casefold() in candidates


out = {'settings': sys.argv[1], 'database': str(settings.DATABASES['default']['NAME']), 'source_home': str(SOURCE_HOME)}
with transaction.atomic():
    rk = get_user_model().objects.get(username='RK')
    c = Client(HTTP_HOST='127.0.0.1')
    c.force_login(rk)
    # 1. 资料检索 ledger: every row opens (path resolves inside the source folder, SHA-256 matches).
    rows = ledger_rows(rk)
    bad, on_candidates = [], 0
    for r in rows:
        if r.get('registration_basis') == 'unregistered' or not r.get('sha256'):
            continue
        on_candidates += is_candidate(r['path'])
        try:
            verified(Path(r['display_path']), r['sha256'])
        except Http404 as exc:
            bad.append((r['path'][-90:], str(exc)[:60]))
    out['ledger_rows'] = len(rows)
    out['ledger_rows_checked_open'] = sum(1 for r in rows if r.get('registration_basis') != 'unregistered' and r.get('sha256'))
    out['ledger_rows_on_cleanup_candidates'] = on_candidates
    out['ledger_open_failures'] = bad[:10]
    out['ledger_open_failures_n'] = len(bad)
    # 2. 资料检索 pages: search by the name of files that are cleanup candidates.
    from backend.suppliers.models import HistoricalContract, Supplier
    names = sorted({Path(p).name for p in candidates})[:5] if candidates else ['合同']
    out['contract_search'] = {n[:30]: (lambda r: (r.status_code, Path(n).stem[:12] in r.content.decode('utf8', 'ignore')))(c.get('/contract-search/', {'q': Path(n).stem[:12]}))
                              for n in names}
    # 3. Supplier, history and amount pages; every amount evidence file resolves with its SHA-256.
    pages = {'/suppliers/': 0, '/suppliers/history/': 0, '/suppliers/history/amounts/': 0, '/suppliers/history/amounts/?tab=anomaly': 0}
    top = Supplier.objects.filter(historical_contracts__amount_state='extracted').order_by('name').first()
    pages[f'/suppliers/records/{top.pk}/'] = 0
    evidence_bad, evidence_on_candidates, details = [], 0, 0
    for row in HistoricalContract.objects.exclude(amount_evidence={}):
        e = row.amount_evidence
        if not e.get('path'):
            continue
        path = local_original(e['path'])
        evidence_on_candidates += is_candidate(e['path'])
        try:
            verified(path, e['sha256'])
        except Http404 as exc:
            evidence_bad.append((row.title[:30], str(exc)[:50]))
        if is_candidate(e['path']) and details < 5:
            pages[f'/suppliers/history/{row.pk}/'] = 0
            details += 1
    sources_bad = 0
    for row in HistoricalContract.objects.filter(state__in=('auto', 'confirmed')):
        for s in row.sources:
            p = local_original(s['path'])
            if not p.is_file():
                sources_bad += 1
    for url in pages:
        pages[url] = c.get(url).status_code
    out['pages'] = pages
    out['amount_evidence_checked'] = HistoricalContract.objects.exclude(amount_evidence={}).count()
    out['amount_evidence_on_cleanup_candidates'] = evidence_on_candidates
    out['amount_evidence_failures'] = evidence_bad[:10]
    out['history_source_files_missing'] = sources_bad
    # 4. The amount of contracts whose evidence is a cleanup candidate is still found in its paragraph.
    from backend.suppliers import contract_amounts
    same = differ = 0
    for row in HistoricalContract.objects.filter(amount_state='extracted').prefetch_related('candidates'):
        if not is_candidate(row.amount_evidence.get('path', '')):
            continue
        state, amount, evidence, _, _ = contract_amounts.from_documents(row)
        if (state, amount, evidence.get('locator')) == ('extracted', row.extracted_amount, row.amount_evidence.get('locator')):
            same += 1
        else:
            differ += 1
    out['amounts_on_candidates_reextracted_same'] = same
    out['amounts_on_candidates_reextracted_differ'] = differ
    # 5. Excel history prices: sheet preview and original download for sources that are cleanup candidates.
    from backend.core.models import ExcelPriceIntake, NativeExcelPriceCandidate
    excel = {}
    native = [x for x in NativeExcelPriceCandidate.objects.select_related('source')[:20000]
              if is_candidate(Path(x.source.original_root) / x.source.relative_path)]
    seen = set()
    for x in native:
        if x.source_id in seen or len(seen) >= 4:
            continue
        seen.add(x.source_id)
        excel[f'NATIVE {x.source.relative_path[-40:]}'] = (c.get(f'/prices/unified/NATIVE/{x.pk}/sheet/').status_code,
                                                          c.get(f'/prices/unified/NATIVE/{x.pk}/original/').status_code)
    intake = [x for x in ExcelPriceIntake.objects.all()[:20000] if is_candidate(x.source_path)][:3]
    for x in intake:
        excel[f'EXCEL {x.source_path[-40:]}'] = (c.get(f'/prices/unified/EXCEL/{x.pk}/sheet/').status_code,)
    excel['search 风机盘管'] = (c.get('/prices/unified/', {'q': '风机盘管'}).status_code,)
    out['native_prices_on_candidates'] = len(native)
    out['excel_intake_on_candidates'] = sum(1 for x in ExcelPriceIntake.objects.all() if is_candidate(x.source_path))
    out['excel'] = excel
    # 6. Quotations.
    from backend.quotation.models import QuoteDraft
    quotes = list(QuoteDraft.objects.all()[:3])
    out['quotations'] = {'/quotations/': c.get('/quotations/').status_code,
                         **{f'/quotations/{q.pk}/': c.get(f'/quotations/{q.pk}/').status_code for q in quotes},
                         **{f'/quotations/{q.pk}/reference-candidates/': c.get(f'/quotations/{q.pk}/reference-candidates/').status_code for q in quotes[:1]}}
    # 7. AI file tools (no model call): find and read a file that is a cleanup candidate.
    from backend.assistant import tools
    ctx = {'actor': rk, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': None, 'can_sql': True}
    ai = {}
    readable = sorted(n for n in {Path(p).name for p in candidates} if n.lower().endswith(('.docx', '.doc', '.xlsx')))[:3] or names[:3]
    for n in readable:
        found = tools.search_files(ctx, {'q': Path(n).stem[:14]})
        hits = [h for h in found['files'] if Path(h['path']).name == n] or found['files']
        ai[n[:30]] = {'hits': found['total']}
        if hits:
            try:
                read = tools.read_file(ctx, {'path': hits[0]['path']})
                ai[n[:30]].update(read='ok', chars=read['chars'], resolved_under_source_home=str(read['path']).startswith(str(SOURCE_HOME)))
            except tools.ToolError as exc:
                ai[n[:30]].update(read='error', detail=str(exc)[:80])
    out['ai_files'] = ai
    out['ai_suppliers'] = len(tools.suppliers(ctx, {'q': top.name[:6]})['suppliers'])
    transaction.set_rollback(True)
Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
print(json.dumps(out, ensure_ascii=False, indent=1, default=str))

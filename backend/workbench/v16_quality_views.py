"""V16 source-wise read-only quality dashboard; no price publication.

Displays actual checkpoint progress from the V16 isolated SQLite. Only
sources with separately granted RK source-sha permission can appear in
the per-source table. Whole-corpus aggregate QA metrics contain no
ungranted source title/path or private original PDF contents.
"""
from __future__ import annotations
from pathlib import Path
from contextlib import closing
import sqlite3,json
from django.contrib.auth.decorators import login_required,permission_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_GET
from . import v9_queue_store as store
from . import v9_review_views as v9view

DATABASE=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/v16-all-1349-source-ledger.sqlite3"
@require_GET
@login_required
@permission_required("core.review_v9_stage",raise_exception=True)
def overview(request):
    v9view.registry_only()
    permitted=store.permitted_sources(request.user.pk)
    if not permitted:raise PermissionDenied("RK has no source-specific PDF grants")
    if not DATABASE.is_file():
        raise RuntimeError("V16 provenance-backed ledger has not been initialized")
    with closing(sqlite3.connect("file:"+DATABASE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        total=db.execute("""SELECT count(*),coalesce(sum(page_count),0),
          coalesce(sum(machine_rows),0),coalesce(sum(machine_error_pages),0)
          FROM sources""").fetchone()
        done=db.execute("""SELECT
             sum(independent_det_status IN ('DONE_V16','DONE_REUSED_V14')),
             sum(independent_rec_status IN ('DONE_V16','DONE_REUSED_V14')),
             sum(independent_det_status='BLOCKED_RETRY_EXHAUSTED'
                OR independent_rec_status='BLOCKED_TEXT_RECHECK'),
             sum(source_truth_status='SOURCE_TRUTH_VERIFIED'),
             sum(independent_image_origin='ISOLATED_RE_RENDER_FROM_SOURCE_PDF')
             FROM pages""").fetchone()
        allrows=db.execute("""SELECT source_id,sha,page_count,machine_rows,
             machine_technical_status,source_machine_issue_pages,
             (SELECT count(*) FROM pages p WHERE p.source_sha=s.sha AND
                  p.independent_det_status IN ('DONE_V16','DONE_REUSED_V14')) AS detected,
             (SELECT count(*) FROM pages p WHERE p.source_sha=s.sha AND
                  p.independent_rec_status IN ('DONE_V16','DONE_REUSED_V14')) AS recognized
             FROM sources s ORDER BY
                CASE WHEN s.machine_technical_status LIKE 'BLOCKED%' THEN 0
                     WHEN s.machine_technical_status LIKE 'IN_PROGRESS%' THEN 1
                     ELSE 2 END,
                s.source_machine_issue_pages DESC,s.source_id""").fetchall()
    screened=blocked=progress=0
    allowed=[]
    for a in allrows:
        if a[2]==0:
            derived="BLOCKED_ORIGINAL_PDF_UNREADABLE_ZERO_PAGES"
        elif a[4].startswith("BLOCKED"):
            derived=a[4]
        elif a[6]<a[2] or a[7]<a[2]:
            derived="IN_PROGRESS_INDEPENDENT_SOURCE_IMAGE_CHECK"
        elif a[5]:
            derived="MACHINE_DOUBLE_OCR_SCREENED_HAS_SOURCE_RISK_OR_UNPROVEN_LINES"
        else:
            derived="MACHINE_DOUBLE_OCR_SCREENED_SOURCE_TRUTH_NOT_APPROVED"
        if derived.startswith("BLOCKED"):blocked+=1
        elif derived.startswith("IN_PROGRESS"):progress+=1
        else:screened+=1
        if a[1] in permitted:
            allowed.append(dict(source_id=a[0],page_count=a[2],
                machine_rows=a[3],machine_status=derived,
                machine_issue_pages=a[5],
                independent_detected_pages=a[6],independent_recognized_pages=a[7]))
    page=Paginator(allowed,40).get_page(request.GET.get("page"))
    return render(request,"workbench/v16_quality_overview.html",dict(
        nav="v9_review",sources=total[0],pages=total[1],machine_drafts=total[2],
        machine_original_errors=total[3],detected=done[0] or 0,
        independently_recognized=done[1] or 0,
        source_truth_approved=done[3] or 0,
        technical_blocked_pages=done[2] or 0,
        V16_missing_images_rendered=done[4] or 0,
        source_technical_screened=screened,
        source_technically_blocked=blocked,
        source_technical_in_progress=progress,
        V16_full_PDFs_without_checkpoint=1,
        per_source=page,visible_source_count=len(allowed),
        approved_prices=0,
        independent_source_row_recall_not_yet_verified=True))

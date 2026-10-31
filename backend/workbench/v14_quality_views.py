"""Read-only live V14 corpus quality cockpit for authorized RK V9 reviewers.

Aggregate counts are from isolated quality snapshots. Document-level names
and pages are shown only for sources individually granted to this user.
No record editing, no PDF source exposure beyond existing grants,
no inference that a completed machine check equals a formally correct price.
"""
from __future__ import annotations
import csv,json,sqlite3
from pathlib import Path
from collections import Counter
from contextlib import closing
from django.contrib.auth.decorators import login_required,permission_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.http import require_GET
from . import v9_queue_store as store
from . import v9_review_views as v9views

QA=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
DET_DB=QA/"v14-independent-page-layout-1501/v14-independent-detector-1501.sqlite3"
GEO_DB=QA/"v14-zero-draft-1501-geometry/v14-geometry-checkpoint.sqlite3"
NUMERIC_JOURNAL=QA/"v14-zero-draft-1501-geometry/v14-1063-v6-cell-independent-readback.jsonl"
NEW_TEXT_JOURNAL=QA/"v14-independent-page-layout-1501/v14-new-independent-detected-region-v6-text.jsonl"
SOURCE_QUEUE=QA/"V13-P0-P1-HIGH-RISK-PDFS-AGGREGATED.csv"
V15_IMAGE_EVIDENCE=QA/"v15-source-original-evidence/V15-7-17-original-source-review-summary.json"
V15_RANDOM_SOURCE_DET=QA/"v15-independent-64-blind-source-pages/v15-source-blind-64-detector-summary.json"
V15_RANDOM_P3_TEXT=QA/"v15-independent-64-blind-source-pages/v15-P3-blind-source-classification-summary.json"
def quality_summary(path):
    if not path.is_file():return {}
    return json.loads(path.read_text("utf8"))
def jsonl_stats(path,field=None):
    if not path.is_file():return 0,0
    count=0;yes=0
    with path.open("r",encoding="utf8") as f:
        for line in f:
            if not line.strip():continue
            item=json.loads(line)
            count+=1
            if field and item.get(field):yes+=1
    return count,yes
def sql_counts(path,stmt):
    if not path.is_file():return 0
    with closing(sqlite3.connect("file:"+path.resolve().as_posix()+"?mode=ro",uri=True)) as c:
        return int(c.execute(stmt).fetchone()[0] or 0)
@login_required
@permission_required("core.review_v9_stage",raise_exception=True)
@require_GET
def cockpit(request):
    v9views.registry_only()
    source_grants=store.permitted_sources(request.user.pk)
    if not source_grants:raise PermissionDenied("Source reviewer has no authorized PDF")
    grid=sql_counts(GEO_DB,"SELECT count(*) FROM page_checks")
    positive=sql_counts(GEO_DB,"SELECT count(*) FROM page_checks WHERE candidate_count>0")
    numeric,agreements=jsonl_stats(NUMERIC_JOURNAL,"all_three_independent_numeric_cells_consistent")
    independent_det=sql_counts(DET_DB,"SELECT count(*) FROM independent_page_detection WHERE status='DETECTION_DONE'")
    unmatched_boxes=sql_counts(DET_DB,"SELECT coalesce(sum(new_region_count),0) FROM independent_page_detection WHERE status='DETECTION_DONE'")
    new_text,_=jsonl_stats(NEW_TEXT_JOURNAL)
    v15_evidence=quality_summary(V15_IMAGE_EVIDENCE)
    v15_sample=quality_summary(V15_RANDOM_SOURCE_DET)
    v15_lowrisk=quality_summary(V15_RANDOM_P3_TEXT)
    p0p1=[]
    with SOURCE_QUEUE.open("r",encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            if r["source_sha"] not in source_grants:continue
            p0p1.append(dict(source_id=r["source_id"],
                high_risk_pages=int(r["total_P0_P1_source_pages"]),
                p0=int(r["P0_source_pages"]),p1=int(r["P1_source_pages"]),
                source_pages=r["pages"]))
    p0p1.sort(key=lambda r:(-r["p0"],-r["p1"],r["source_id"]))
    pager=Paginator(p0p1,30).get_page(request.GET.get("page"))
    return render(request,"workbench/v14_quality_cockpit.html",dict(
        nav="v9_review",
        corpus_pdf_count=1349,corpus_pages=14265,
        machine_draft_rows=9976,
        high_risk_pages=1986,other_machine_triaged=485,
        zero_draft_source_pages=1501,
        zero_draft_first_pass=grid,
        first_ocr_triple_pages=positive,primary_triples=1484,
        novel_triples=1063,
        independent_price_numeric_checked=numeric,
        independent_price_numeric_agreed=agreements,
        independent_numeric_disagreements=max(0,numeric-agreements),
        second_page_detector_checked=independent_det,
        novel_detected_text_box_count=unmatched_boxes,
        new_regions_second_text_readback=new_text,
        v15_new_full_row_proposals=v15_evidence.get("original_source_row_observed_machine_candidates",0),
        v15_dual_numeric_image_cases=v15_evidence.get("total_V5_V6_numeric_disputes_source_image_crops_prepared",0),
        v15_random_page_detector_done=v15_sample.get("independently_detected_source_pages",0),
        v15_missing_historical_source_rasters_regenerated=v15_sample.get("missing_machine_images_independently_regenerated",0),
        v15_P3_full_image_OCR_pages=v15_lowrisk.get("random_P3_page_samples",0),
        v15_P3_suspected_itemized_table_headers=v15_lowrisk.get("suspicious_real_Boq_headers_in_this_sample",0),
        remaining_V13_held=237,
        V9_pending_candidates=1454,
        high_risk_total_source_pdf_count=470,
        accessible_source_pdf_count=len(p0p1),
        source_page= pager,
        all_source_image_rows_human_or_authoritative_verified=False,
        exact_source_price_recall_unknown=True))

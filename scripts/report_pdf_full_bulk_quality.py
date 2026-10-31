"""Read-only quality triage of the isolated full PDF machine-drafts corpus.

Outputs candidate review queues for source-image inspection, never ratings of
recall or accuracy. Makes NO modifications to the machine SQLite/price registry.
"""
from __future__ import annotations
import argparse,csv,json,sqlite3
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import ROOT, DATA

BASE=DATA/"machine-all-14265-bulk-20261017"
DB=BASE/"machine-drafts.sqlite3"
OUT=BASE/"quality-review"
PRICE_TERMS=("报价","清单","单价","预算","结算","工程量","价格","询价")
SECONDARY_TERMS=("合同","招标","采购")
CRITICAL_ARITH={"MISMATCH","INVALID_NUMBER"}
FIELDS=("item_name","unit","quantity","unit_price","amount")

def write_csv(path,rows,cols):
    with path.open("w",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=cols,extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

def run(limit):
    OUT.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(DB.resolve().as_uri()+"?mode=ro",uri=True,timeout=45)
    conn.row_factory=sqlite3.Row
    try:
        conn.execute("pragma busy_timeout=45000")
        page_rows=[dict(r) for r in conn.execute("""
            SELECT c.page_key,c.source_id,c.page_number,c.status,c.draft_count,
            c.review_reason,c.method,c.image_path,c.ocr_json,c.elapsed_ms,
            d.source_path,d.document_role
            FROM machine_page_checkpoint c
            JOIN source_documents d ON d.sha=c.source_sha256
            WHERE c.status IN ('STRUCTURED','REVIEW_REQUIRED','ERROR')
            ORDER BY c.updated_at DESC
        """)]
        row_drafts=[dict(r) for r in conn.execute("""
            SELECT r.draft_id,r.page_key,r.source_id,r.page_number,
            r.item_name,r.project_feature,r.unit,r.quantity,r.unit_price,
            r.amount,r.arithmetic_status,r.review_status,
            d.source_path,c.image_path,c.ocr_json
            FROM machine_row_drafts r
            JOIN machine_page_checkpoint c ON c.page_key=r.page_key
            JOIN source_documents d ON d.sha=r.source_sha256
            ORDER BY r.source_id,r.page_number,r.row_index
        """)]
        totals=dict(conn.execute("select status,count(*) from machine_page_checkpoint group by status"))
    finally:conn.close()
    error_pages=[p for p in page_rows if p["status"]=="ERROR"]
    drawing_skips=[p for p in page_rows if p["method"]=="PREOCR_SKIP_DRAWING_V1"]
    pages=[]
    for p in page_rows:
        if p["status"]=="ERROR" or p["draft_count"]!=0 or p["method"]=="PREOCR_SKIP_DRAWING_V1":continue
        title=Path(p["source_path"]).name
        price_hint=any(t in title for t in PRICE_TERMS)
        secondary_hint=any(t in title for t in SECONDARY_TERMS)
        reason=(p["review_reason"] or "")
        signal=any(t in reason for t in (
            "HEADER_NOT_IDENTIFIED","REQUIRED_COLUMN_MISSING","PRICE_CELL",
            "ROW_LEVEL_ISSUE","MISSING_ITEM_OR_UNIT","NO_NUMERIC_QUANTITY"))
        rank=("HIGH_PRICE_FILENAME" if price_hint else
              "MEDIUM_OCR_SIGNAL" if signal else
              "LOW_CONTRACT_OR_PURCHASE_FILENAME" if secondary_hint else
              "UNASSESSED_OR_NONPRICE")
        pages.append(dict(**p,risk_group=rank,
                          visual_page_classification="",visual_true_price_rows="",
                          visual_confirmed_missed_rows="",human_review_note="",
                          human_reviewer="",human_reviewed_at=""))
    order={"HIGH_PRICE_FILENAME":0,"MEDIUM_OCR_SIGNAL":1,
           "LOW_CONTRACT_OR_PURCHASE_FILENAME":2,"UNASSESSED_OR_NONPRICE":3}
    pages.sort(key=lambda p:(order[p["risk_group"]],p["source_id"],p["page_number"]))
    rows=[]
    for r in row_drafts:
        missing=[f for f in FIELDS if not str(r.get(f) or "").strip()]
        problems=[]
        if r["arithmetic_status"] in CRITICAL_ARITH:problems.append("ARITHMETIC_"+r["arithmetic_status"])
        if missing:problems.append("MISSING_"+",".join(missing))
        if r["arithmetic_status"]=="NOT_EVALUATED":problems.append("NOT_EVALUATED")
        if not problems and r["review_status"]!="PENDING_VISUAL":problems.append("OTHER_REVIEW_REQUIRED")
        if not problems:continue
        rows.append(dict(**r,issue=";".join(problems),
                         original_image_checked="",corrected_item_name="",
                         corrected_project_feature="",corrected_unit="",
                         corrected_quantity="",corrected_unit_price="",
                         corrected_amount="",reviewer_note="",
                         review_decision="",human_reviewer="",reviewed_at=""))
    rows.sort(key=lambda r:(0 if r["arithmetic_status"] in CRITICAL_ARITH else 1,
                            0 if r["issue"].startswith("MISSING") else 1,
                            r["source_id"],r["page_number"]))
    if pages:write_csv(OUT/"zero-row-source-visual-review.csv",pages,list(pages[0]))
    if rows:write_csv(OUT/"field-and-arithmetic-review.csv",rows,list(rows[0]))
    if error_pages:write_csv(OUT/"processing-errors.csv",error_pages,list(error_pages[0]))
    if drawing_skips:write_csv(OUT/"drawing-skip-source-audit.csv",drawing_skips,list(drawing_skips[0]))
    summary=dict(generated_utc=datetime.now(timezone.utc).isoformat(),
       data_scope="current_read_only_machine_db_not_frozen_blind100",
       machine_page_status=totals,
       machine_rows_examined=len(row_drafts),
       zero_row_pages=len(pages),
       machine_processing_errors=len(error_pages),
       drawing_pages_skipped_ocr=len(drawing_skips),
       drawing_skip_not_price_verified=True,
       zero_row_page_risk_classes=dict(Counter(p["risk_group"] for p in pages)),
       field_or_arithmetic_review_rows=len(rows),
       arithmetic_failure_rows=sum(r["arithmetic_status"] in CRITICAL_ARITH for r in row_drafts),
       row_visual_validation_performed=False,
       all_zero_row_risks_are_unconfirmed=True,
       approved_prices_added=0,
       visual_review_file=str(OUT/"zero-row-source-visual-review.csv"),
       field_review_file=str(OUT/"field-and-arithmetic-review.csv"),
       processing_errors_file=str(OUT/"processing-errors.csv"),
       drawing_skip_audit_file=str(OUT/"drawing-skip-source-audit.csv"))
    (OUT/"quality-triage-summary.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--limit",type=int,default=0,help="reserved; default all rows")
    args=ap.parse_args()
    run(args.limit)

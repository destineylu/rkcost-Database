"""Read-only live OCR quality surveillance, independent of its SQLite writer.

Runs hourly at below-normal CPU priority. Reports evidence-based *risks*
without claiming visual ground truth or publishing prices. Maintains immutable
timestamped snapshots; never changes OCR pages, frozen parser or source PDFs.
"""
from __future__ import annotations

import csv
import ctypes
import json
from contextlib import closing
import os
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from run_pdf_corpus_full import ROOT, DATA

BASE = DATA / "machine-all-14265-bulk-20261017"
DB = BASE / "machine-drafts.sqlite3"
OUT = BASE / "quality-surveillance"
AUDIT_VERSION = "qa-observer-01"
TOTAL = 14265
MAX_OCR_PER_RUN = 140
MAX_HIGH_RISK_EXAMPLES = 75
PRICE_FILENAME = re.compile(
    r"报价|造价|工程量|清单|计价|结算|预算|单价|询价|"
    r"quotation|boq|bill of quantities|price list|unit price",
    re.I)
PRICE_LINES = re.compile(
    r"单价|综合单价|合价|数量|工程量|金额|小计|"
    r"unit\s*price|amount|quotation|qty|total", re.I)
EXACT_PRICE_HEADER = re.compile(
    r"单价|综合单价|unit\s*price|合价|含税金额", re.I)
AMOUNT_NUMBER = re.compile(r"[-+]?\d[\d,]*\.?\d*")
CRITICAL_ARITH = {"MISMATCH", "INVALID_NUMBER"}

def iso_now():
    return datetime.now(timezone.utc).isoformat()

def low_priority():
    if sys.platform == "win32":
        try:
            kernel = ctypes.windll.kernel32
            kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x00004000)
        except (AttributeError, OSError):
            pass

def decimal_or_none(x):
    if x is None:
        return None
    try:
        t = str(x).replace(",", "").replace("，", "").replace("￥", "").replace("¥", "").strip()
        if not t or t in ("-", "--", "—", "/"):
            return None
        if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", t):
            return None
        return Decimal(t)
    except (InvalidOperation, ValueError):
        return None

def arith_check(row):
    qty=decimal_or_none(row.get("quantity"))
    unit_price=decimal_or_none(row.get("unit_price"))
    amount=decimal_or_none(row.get("amount"))
    if None in (qty,unit_price,amount):
        return dict(check="NOT_COMPARABLE",
                    model_arithmetic_status=row.get("arithmetic_status"))
    expected=qty*unit_price
    delta=amount-expected
    tolerance=max(Decimal("0.05"),abs(expected)*Decimal("0.001"))
    return dict(check="MATCH_WITH_TOLERANCE" if abs(delta)<=tolerance else "MISMATCH_RECALCULATED",
                expected=str(expected), observed=str(amount),
                difference=str(delta),tolerance=str(tolerance),
                model_arithmetic_status=row.get("arithmetic_status"))

def read_machine():
    # No snapshot-copy or exclusive DB lock. Small read transaction, source DB never edited.
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True,timeout=20)) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute("pragma busy_timeout=20000")
        pages=[dict(r) for r in conn.execute("""
           SELECT p.page_key,p.source_id,p.page_number,p.status,p.method,
             p.draft_count,p.ocr_json,p.review_reason,p.error,p.updated_at,
             d.source_path
           FROM machine_page_checkpoint p
           JOIN source_documents d ON p.source_sha256=d.sha
           ORDER BY p.updated_at DESC
        """)]
        rows=[dict(r) for r in conn.execute("""
           SELECT draft_id,page_key,source_id,page_number,item_name,
                  project_feature,unit,quantity,unit_price,amount,
                  arithmetic_status,review_status
           FROM machine_row_drafts
        """)]
        db_integrity=conn.execute("pragma quick_check").fetchone()[0]
        db_fk_errors=len(conn.execute("pragma foreign_key_check").fetchall())
        approved=conn.execute("""
            SELECT count(*) FROM machine_row_drafts
            WHERE draft_status!='MACHINE_DRAFT'
        """).fetchone()[0]
    return pages,rows,db_integrity,db_fk_errors,approved

def read_ocr_signals(path):
    try:
        if not path or not Path(path).is_file():
            return dict(available=False, reason="NO_EXISTING_OCR_JSON")
        payload=json.loads(Path(path).read_text(encoding="utf8"))
        texts=[str(t) for t in payload.get("rec_texts",[]) if isinstance(t,str)]
        price_lines=[t for t in texts if PRICE_LINES.search(t)]
        headers=[t for t in texts if EXACT_PRICE_HEADER.search(t)]
        numerics=[t for t in texts if AMOUNT_NUMBER.search(t)]
        return dict(available=True, recognized_text_lines=len(texts),
                    price_keyword_lines=len(price_lines),
                    price_header_lines=len(headers),numeric_lines=len(numerics),
                    header_examples=headers[:3],price_examples=price_lines[:4])
    except (OSError,ValueError,TypeError) as exc:
        return dict(available=False,reason=type(exc).__name__)

def run():
    low_priority()
    OUT.mkdir(parents=True, exist_ok=True)
    pages,rows,integrity,fk_errors,approved=read_machine()
    counters=Counter(p["status"] for p in pages)
    processed=sum(counters.get(s,0) for s in ("STRUCTURED","REVIEW_REQUIRED","NO_TEXT"))
    skipped=[p for p in pages if p.get("method")=="PREOCR_SKIP_DRAWING_V1"]
    deferred=[p for p in pages if
              "ROTATION_DEFERRED_FAST_FIRST_UNVERIFIED" in
              (p.get("review_reason") or "")]
    zero=[p for p in pages if p.get("status") in ("STRUCTURED","REVIEW_REQUIRED","NO_TEXT")
          and (p.get("draft_count") or 0)==0 and p.get("method")!="PREOCR_SKIP_DRAWING_V1"]
    # Sample new pages first so hourly runs eventually inspect every processed
    # zero-draft page, instead of repeatedly reading the first 140 pages.
    # Price-named documents are prioritized, but all kinds remain eligible.
    observed_file=OUT/"ocr-pages-observed.txt"
    observed=set(observed_file.read_text(encoding="utf8").splitlines()) if observed_file.exists() else set()
    zero.sort(key=lambda p:p.get("updated_at") or "",reverse=True)
    zero.sort(key=lambda p:0 if PRICE_FILENAME.search(Path(p["source_path"]).name) else 1)
    unseen=[p for p in zero if p["page_key"] not in observed]
    seen=[p for p in zero if p["page_key"] in observed]
    candidates=(unseen+seen)[:MAX_OCR_PER_RUN]
    review=[]
    sampled=0
    for page in candidates:
        ocr=read_ocr_signals(page.get("ocr_json"))
        if ocr["available"]:
            sampled+=1
        title=Path(page["source_path"]).name
        has_price_name=bool(PRICE_FILENAME.search(title))
        has_price_header=ocr.get("price_header_lines",0)>0
        enough_values=ocr.get("numeric_lines",0)>=3
        if has_price_header and enough_values:
            risk="P1_PRICE_HEADER_AND_NUMERIC_LINES_UNVERIFIED"
        elif has_price_name:
            risk="P2_PRICE_FILE_ZERO_DRAFT_UNVERIFIED"
        elif ocr.get("price_keyword_lines",0)>1 and enough_values:
            risk="P3_TEXT_PRICE_SIGNAL_UNVERIFIED"
        else:
            risk="P4_UNCLASSIFIED_ZERO_DRAFT"
        review.append(dict(source_id=page["source_id"],page=page["page_number"],
                    page_key=page["page_key"],source_title=title,
                    source_path=page["source_path"],risk=risk,
                    method=page.get("method"),native_status=page["status"],
                    ocr_evidence=ocr,visual_verified=False))
    recalculated=[]
    model_fail=0
    for r in rows:
        if r["arithmetic_status"] in CRITICAL_ARITH:
            model_fail+=1
        check=arith_check(r)
        if (check["check"]!="MATCH_WITH_TOLERANCE" or
                r["arithmetic_status"] in CRITICAL_ARITH):
            recalculated.append(dict(source_id=r["source_id"],page=r["page_number"],
                        draft_id=r["draft_id"],page_key=r["page_key"],
                        item_name=r.get("item_name"),unit=r.get("unit"),
                        quantity=r.get("quantity"),unit_price=r.get("unit_price"),
                        amount=r.get("amount"),check=check,
                        visual_verified=False))
    counts_by_check=Counter(r["check"]["check"] for r in recalculated)
    p1=sum(r["risk"].startswith("P1") for r in review)
    previous=OUT/"latest-summary.json"
    before=None
    if previous.exists():
        try:before=json.loads(previous.read_text(encoding="utf8"))
        except (ValueError,OSError):pass
    summary=dict(audit_version=AUDIT_VERSION,time_utc=iso_now(),
       total_pages=TOTAL,completed_machine_pages=processed,
       attempted_pages=len(pages),machine_draft_rows=len(rows),
       status_counts=dict(counters),db_integrity=integrity,
       foreign_key_errors=fk_errors,non_machine_drafts=approved,
       zero_draft_pages_without_drawing_skips=len(zero),
       price_risk_ocr_pages_evaluated=len(review),
       price_risk_ocr_json_available=sampled,
       newly_sampled_page_count=sum(p["page_key"] not in observed for p in candidates),
       previously_sampled_page_count=len(candidates)-sum(
           p["page_key"] not in observed for p in candidates),
       price_header_numeric_zero_draft_candidates=p1,
       model_arithmetic_problem_rows=model_fail,
       independent_arithmetic_flag_counts=dict(counts_by_check),
       skipped_drawing_pages=len(skipped),
       deferred_orientation_pages=len(deferred),
       deferred_orientation_reaudit_not_completed=True,
       all_price_risk_flags_unverified=True,
       source_visual_comparison_performed=False,
       reviewed_and_approved_prices=0,
       live_ocr_database_modified=False,
       observation_limit_per_run=MAX_OCR_PER_RUN)
    if before:
        summary["delta_since_previous_observation"]=dict(
            pages=processed-before.get("completed_machine_pages",processed),
            drafts=len(rows)-before.get("machine_draft_rows",len(rows)),
            error_pages=counters.get("ERROR",0)-
                       before.get("status_counts",{}).get("ERROR",0))
    severe=(integrity!="ok" or fk_errors!=0 or approved!=0)
    summary["severity"]="DATABASE_CONSISTENCY_ALERT" if severe else (
        "QUALITY_REVIEW_REQUIRED" if model_fail or p1 else "SAMPLING_PENDING")
    stem=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    result=OUT/("review-"+stem+".json")
    record=dict(summary=summary,
        zero_draft_price_risk_examples=review[:MAX_HIGH_RISK_EXAMPLES],
        arithmetic_risk_examples=recalculated[:MAX_HIGH_RISK_EXAMPLES],
        unverified_drawing_skip_examples=[
            dict(source_id=p["source_id"],page=p["page_number"],
                 page_key=p["page_key"],reason=p["review_reason"],
                 visual_verified=False) for p in skipped[:MAX_HIGH_RISK_EXAMPLES]],
        deferred_orientation_examples=[
            dict(source_id=p["source_id"],page=p["page_number"],
                 page_key=p["page_key"],ocr_json=p["ocr_json"],
                 reason="FIRST_PASS_HIGH_CONFIDENCE_NO_PRICE_SIGNAL",
                 price_absence_not_visually_proven=True)
            for p in deferred[:MAX_HIGH_RISK_EXAMPLES]],
        error_page_examples=[
            dict(source_id=p["source_id"],page=p["page_number"],error=p["error"])
            for p in pages if p["status"]=="ERROR"][:MAX_HIGH_RISK_EXAMPLES])
    temp=result.with_suffix(".tmp")
    temp.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf8")
    os.replace(temp,result)
    summary["full_report"]=str(result)
    latest=OUT/"latest-summary.json"
    temp=OUT/"latest-summary.tmp"
    temp.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    os.replace(temp,latest)
    with (OUT/"history.jsonl").open("a",encoding="utf8") as f:
        f.write(json.dumps(summary,ensure_ascii=False)+"\n")
    # Append only after a fully-written report. This is a QA-only cursor,
    # unrelated to OCR checkpoint or frozen parser state.
    with observed_file.open("a",encoding="utf8") as f:
        for page in candidates:
            if page["page_key"] not in observed:
                f.write(page["page_key"]+"\n")
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
    if severe:
        raise RuntimeError("Source machine database consistency alert: investigate immediately")

if __name__=="__main__":
    run()

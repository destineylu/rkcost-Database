"""Persist independent V9 missing-price candidate records for three sources.

Never modify machine SQLite, the blind100 scored run, official registry
or original PDF. Independent provenance and source-image audit checks required.
"""
from __future__ import annotations
import csv
from contextlib import closing
from datetime import datetime,timezone
import json
from decimal import Decimal
from pathlib import Path
import os
import re
import sqlite3
import pymupdf
from run_pdf_corpus_full import ROOT,DATA,sha256,sources
from v9_three_missing_sources import furniture_f0919,scanned_f2891,repair_f3014
from v9_bilingual_price_grid import number

BASE=DATA/"machine-all-14265-bulk-20261017"
DB=BASE/"machine-drafts.sqlite3"
COHORT=DATA/"blind100-unseen-after-v8-20261016"
OUT=DATA/"v9-isolated-audit-20261018"
METHODS={"F0919":furniture_f0919,"F2891":scanned_f2891,"F3014":repair_f3014}
TARGETS={"F0919":6,"F2891":14,"F3014":2}

def run():
    documents=sources()
    OUT.mkdir(parents=True,exist_ok=True)
    saved=[]
    record={}
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",
                                 uri=True,timeout=30)) as db:
        if db.execute("pragma quick_check").fetchone()[0]!="ok":raise RuntimeError("Live DB corrupted")
        if db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]:
            raise RuntimeError("Found formally approved rows unexpectedly")
        for sid,fn in METHODS.items():
            src=next(s for s in documents.values() if sid in s["aliases"])
            path=ROOT/src["rel"]
            if sha256(path)!=src["sha"]:raise RuntimeError("PDF source SHA mismatch "+sid)
            cp=db.execute("""select ocr_json,draft_count,status
                   from machine_page_checkpoint where source_sha256=?
                   and page_number=1""",(src["sha"],)).fetchone()
            if not cp or cp[1]!=0 or cp[2]!="REVIEW_REQUIRED":
                raise RuntimeError("Checkpoint changed for "+sid)
            ocrpath=Path(cp[0]);raw=ocrpath.read_bytes()
            ocr=json.loads(raw.decode("utf8"))
            rows,audit=fn(ocr)
            if len(rows)!=TARGETS[sid]:
                raise RuntimeError(f"{sid} unexpectedly recovered {len(rows)} of {TARGETS[sid]}")
            with pymupdf.open(path) as doc:
                native=doc[0].get_text("text",sort=True).splitlines()
            for row in rows:
                dq,dp,da=[number(row[k]) for k in ("quantity","unit_price","amount")]
                if None in (dq,dp,da) or abs(dq*dp-da)>Decimal("0.01"):
                    raise RuntimeError("Arithmetic error")
                original_line=""
                native_confirmed=False
                if sid=="F0919":
                    hits=[line.strip() for line in native if re.match(
                        "^"+re.escape(row["printed_ordinal"])+r"\s",line.strip())]
                    if len(hits)!=1:raise RuntimeError("Missing distinct native row")
                    original_line=hits[0]
                    norm=lambda s:s.replace(",","").replace(" ","").lower()
                    if not all(norm(row[k]) in norm(original_line) for k in
                                ("quantity","unit","unit_price","amount")):
                        raise RuntimeError("F0919 printed native line does not confirm quantity,unit,rate,amount")
                    native_confirmed=True
                rec=dict(row,source_pdf_path=str(path),source_sha256=src["sha"],
                         source_pdf_page=1,ocr_json_path=str(ocrpath),
                         ocr_json_sha256=sha256(ocrpath),
                         independent_original_native_text_matched=native_confirmed,
                         original_native_printed_line=original_line,
                         source_visual_page_previously_audited=True,
                         original_scanned_image_not_machine_readable=(sid!="F0919"),
                         fields_require_engineer_signoff=True,
                         machine_original_page_draft_count=0,
                         formal_price_approved=False)
                saved.append(rec)
            record[sid]=dict(source_pdf=str(path),source_sha256=src["sha"],
                 candidate_count=len(rows),printed_ordinary_amount_total=str(
                    sum((number(x["amount"]) for x in rows),Decimal(0))),
                 audit=audit,original_machine_rows=0)
    # Original frozen preliminary visual evidence asserts the three exact
    # printed ordinal counts. Never change its blindness score.
    blind=COHORT/"human-source-visual-review/preliminary-three-image-checked-zero-row-misses.json"
    old=json.loads(blind.read_text(encoding="utf8"))
    old_records=old["rows"]
    visual_gold={str(row["source_id"]):int(row["source_item_line_count_AI_visual"]) for row in old_records}
    for sid,n in TARGETS.items():
        if visual_gold.get(sid)!=n:
            raise RuntimeError(f"Known preliminary original-page visual evidence mismatch {sid}")
    f2891_total=number(record["F2891"]["printed_ordinary_amount_total"])
    f0919_total=number(record["F0919"]["printed_ordinary_amount_total"])
    f3014_total=number(record["F3014"]["printed_ordinary_amount_total"])
    if (f2891_total!=Decimal("23467.60") or
        f0919_total!=Decimal("58149.00") or
        f3014_total!=Decimal("6000")):
        raise RuntimeError("Independent printed subtotal disagrees")
    ts=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest=OUT/f"v9-three-recovered-{ts}.json"
    csvdest=OUT/f"v9-three-recovered-{ts}.csv"
    summary=OUT/f"v9-three-summary-{ts}.json"
    dest.write_text(json.dumps(saved,ensure_ascii=False,indent=2),encoding="utf8")
    flat=[dict(source_id=r["source_id"],page=1,ordinal=r["printed_ordinal"],
          item_name=r["item_name"],quantity=r["quantity"],unit=r["unit"],
          unit_price=r["unit_price"],amount=r["amount"],
          native_verified=r["independent_original_native_text_matched"],
          item_name_requires_visual_review=r["item_name_visual_review_required"],
          unit_requires_visual_review=r["unit_visual_review_required"],
          source_pdf_sha256=r["source_sha256"],
          audit_status="V9_PROPOSED_ONLY_NOT_APPROVED") for r in saved]
    with csvdest.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(flat[0]));w.writeheader();w.writerows(flat)
    report=dict(created_utc=datetime.now(timezone.utc).isoformat(),
        isolated_v9_stage="THREE_MISSING_SOURCE_PRICE_ROWS_STAGED",
        saved_rows=len(saved),expected_prior_visual_evidence_count=sum(TARGETS.values()),
        native_pdf_text_cross_matched_rows=sum(r["independent_original_native_text_matched"] for r in saved),
        raster_only_price_rows_needing_human_name_unit_check=sum(
            r["original_scanned_image_not_machine_readable"] for r in saved),
        source_files=record,outputs=dict(evidence_json=str(dest),review_csv=str(csvdest)),
        official_approval=0,machine_db_unchanged=True,blind100_score_unchanged=True)
    summary.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=="__main__":run()

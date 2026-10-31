"""Produce the final frozen-blind QA triage queue without touching machine DB."""
from __future__ import annotations
import csv,json
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01/qa-reports/blind-100-frozen-20261015/evaluation-results"
REVIEW=QA/"source-image-audit-20261016"
OUT=REVIEW/"blind100-priority-issues.csv"
fields=["priority","scope","source_id","page","sample_id","issue_type","wrong_or_missing_fields","evidence_file","observed_source_problem","next_action","safety"]
with (REVIEW/"visual-price-50.csv").open(encoding="utf-8-sig",newline="") as f:
    rows=list(csv.DictReader(f))
with (REVIEW/"missed-priced-pages.csv").open(encoding="utf-8-sig",newline="") as f:
    missing=list(csv.DictReader(f))
errors=[]
for x in rows:
    bad=[f for f in ["item_name","unit","quantity","unit_price","amount"] if x["visual_"+f] in "EM"]
    if not bad:continue
    priority="P0" if ("unit_price" in bad or "amount" in bad) else "P1"
    errors.append(dict(priority=priority,scope="SAMPLED_PRICE_FIELD",
       source_id=x["source_id"],page=x["page"],sample_id=x["sample_id"],
       issue_type=("WRONG_OCR_OR_FIELD_BINDING" if any(x["visual_"+f]=="E" for f in bad)
                   else "MISSING_PRINTED_FIELD"),
       wrong_or_missing_fields=",".join(bad),evidence_file=x["actual_source_image_crop"],
       observed_source_problem=x["visual_notes"],
       next_action=("Inspect original page layout and exact OCR boxes; add layout-scoped regression for source, then rerun old samples without calling them blind."
                   if "item_name" in bad else
                   "Resolve amount crop/printed amount column and prove with source OCR box. Do not fabricate total from arithmetic alone."),
       safety="MACHINE_REVIEW_ONLY_NO_BUSINESS_PROMOTION"))
for x in missing:
    priority="P0" if x["source_id"] in ("F3529","F1535","F1532","F3272","F3115","F3357") else "P1"
    errors.append(dict(priority=priority,scope="MISSED_PRICED_SOURCE_PAGE",
        source_id=x["source_id"],page=x["page"],sample_id="",
        issue_type="ZERO_EXTRACTED_ROWS_WITH_VISIBLE_ITEMIZED_PRICE_TABLE",
        wrong_or_missing_fields="unrecovered_item_rows",evidence_file=x["source_pdf"],
        observed_source_problem="Source-page image screening identifies price detail table; exact visible row count not independently audited.",
        next_action="Inspect full-resolution source page, characterize headers/rotation/row anchors and count visible priced rows before parser change.",
        safety="NO_INFERRED_PRICES_KEEP_ORIGINAL_OCR_AND_REVIEW_QUEUE"))
errors.sort(key=lambda x:(x["priority"],x["scope"],x["source_id"],str(x["page"])))
with OUT.open("w",encoding="utf-8-sig",newline="") as f:
    w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(errors)
print(json.dumps(dict(
   issues_total=len(errors),
   row_field_issues=sum(x["scope"]=="SAMPLED_PRICE_FIELD" for x in errors),
   zero_extraction_price_pages=sum(x["scope"]=="MISSED_PRICED_SOURCE_PAGE" for x in errors),
   P0=sum(x["priority"]=="P0" for x in errors),
   P1=sum(x["priority"]=="P1" for x in errors),
   saved=str(OUT)),ensure_ascii=False,indent=2))

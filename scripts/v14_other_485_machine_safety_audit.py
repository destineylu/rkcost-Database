"""V14 ledger for other 485 P0/P1 pages, source-row evidence driven.

No human source visual claim. This is machine field/amount/quality triage
for 271 existing-rows, 81 amount-problem, 120 V13-held, 13 isolation-retry pages.
Original OCR DB, V9, source PDFs and published prices remain read-only.
"""
from __future__ import annotations
import sqlite3,csv,json,re,hashlib
from collections import Counter,defaultdict
from pathlib import Path
from contextlib import closing
from decimal import Decimal,InvalidOperation
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
QUEUE=QA/"V13-P0-P1-1986-AUTOMATED-IMAGE-QA-WORKQUEUE.csv"
ORIGINAL=BASE/"machine-drafts.sqlite3"
RETRY=QA/"error-retry-isolated/machine-drafts.sqlite3"
ISSUES=QA/"V11-252-AMOUNT-FACTOR-AND-ROUNDING-TRIAGE.csv"
HELD=QA/"V13-237-UNRESOLVED-DUAL-OCR-SOURCE-REVIEW.csv"
def value(x):
    v=str(x or "").replace(",","").replace("，","").replace("¥","").replace("￥","").strip()
    try:return Decimal(v)
    except (InvalidOperation,ValueError):return None
def readcsv(path):
    with path.open("r",encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def writecsv(path,rows):
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        writer.writeheader();writer.writerows(rows)
    temp.replace(path)
def main():
    allwork=readcsv(QUEUE)
    jobs=[r for r in allwork if r["recommended_automated_check"]!=
            "PP_OCRV6_SOURCE_IMAGE_PRICE_TABLE_CELL_PROPOSAL_AND_PAGE_ROW_COUNT"]
    if len(jobs)!=485:raise ValueError("Nonzero/held/exception/retry queue changed")
    with closing(sqlite3.connect("file:"+ORIGINAL.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        pages={r["page_key"]:dict(r) for r in db.execute("""
          SELECT page_key,source_id,page_number,source_sha256,draft_count,status,ocr_json,image_path
          FROM machine_page_checkpoint
        """)}
        grouped=defaultdict(list)
        for r in db.execute("""
          SELECT page_key,draft_id,source_id,page_number,item_name,project_feature,unit,
                 quantity,unit_price,amount,arithmetic_status,evidence_json
          FROM machine_row_drafts
        """):grouped[r["page_key"]].append(dict(r))
    previous=defaultdict(list)
    for r in readcsv(ISSUES):previous[(r["source_sha256"],int(r["source_pdf_page"]))].append(r)
    held=defaultdict(list)
    for r in readcsv(HELD):held[(r["source_sha256"],int(r["source_pdf_page"]))].append(r)
    with closing(sqlite3.connect("file:"+RETRY.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        retried={(r[0],r[1]):dict(source_sha=r[2],status=r[3],draft_count=r[4],
                    ocr_json=r[5],image_path=r[6]) for r in db.execute("""
           select source_id,page_number,source_sha256,status,draft_count,ocr_json,image_path
           from machine_page_checkpoint
        """)}
    if len(retried)!=13:raise ValueError("Source error retry sidecar changed")
    reports=[];rowrecords=[];counter=Counter()
    for job in jobs:
        pg=pages.get(job["page_key"])
        if not pg or pg["source_sha256"]!=job["source_sha"]:
            raise ValueError("Original machine snapshot not matching work queue")
        checked=grouped.get(job["page_key"],[])
        if len(checked)!=pg["draft_count"]:
            raise ValueError("Source page checkpoint rows not complete")
        missing=0;rounded=0;mismatch=0;unparsable=0
        for row in checked:
            mandatory=[row[k] for k in ("item_name","unit","quantity","unit_price","amount")]
            if not all(str(v or "").strip() for v in mandatory):missing+=1
            q,p,amount=(value(row[k]) for k in ("quantity","unit_price","amount"))
            if any(x is None for x in (q,p,amount)):
                unparsable+=1;label="NUMERIC_FIELD_MISSING_OR_UNPARSABLE"
            else:
                delta=amount-q*p
                rate_limit=abs(q)*Decimal(".005")+Decimal(".01")
                if abs(delta)<=rate_limit:
                    rounded+=1
                    label="PRIMARY_MACHINE_ARITHMETIC_CONSISTENT_WITH_ROUNDING"
                else:
                    mismatch+=1
                    label="PRIMARY_MACHINE_AMBIGUOUS_AMOUNT_OR_COMPOSITE_PRICE"
            rowrecords.append(dict(source_id=row["source_id"],page=row["page_number"],
                draft_id=row["draft_id"],source_page_key=job["page_key"],
                item_name=row["item_name"],unit=row["unit"],
                quantity=row["quantity"],machine_rate=row["unit_price"],
                machine_amount=row["amount"],
                machine_arithmetic_status=row["arithmetic_status"],
                V14_internal_result=label,
                original_PDF_numeric_row_box_not_independently_verified=True,
                original_name_unit_not_independently_readback=True,
                no_formal_source_price_approval=True))
        scope=job["recommended_automated_check"]
        old_amount_cases=previous.get((job["source_sha"],int(job["page"])),[])
        unresolved=held.get((job["source_sha"],int(job["page"])),[])
        retry=retried.get((job["source_id"],int(job["page"])))
        if scope=="RETRIED13_ORIGINAL_PDF_VISUAL_PAGE_TYPE_VERIFY":
            if not retry or retry["source_sha"]!=job["source_sha"] or retry["status"]=="ERROR":
                raise ValueError("13 isolated ERROR source retry evidence missing")
            label="ISOLATED_OCR_RETRY_EXECUTED_PAGE_TYPE_OR_PRICE_ABSENCE_UNPROVEN"
            if retry["draft_count"]!=0:
                label="ISOLATED_OCR_RETRY_HAS_PRICE_ROW_MACHINE_PROPOSALS_NEED_REVIEW"
        elif scope=="V13_DUAL_OCR_RECONCILIATION_STILL_HELD_OR_NEWLY_STAGED":
            label=("SOURCE_HELD_2_ENGINE_PRICE_FIELDS_STILL_UNRESOLVED"
                   if unresolved else "SOURCE_V13_HELD_COHORT_HAS_NO_CURRENT_REMAINING_ISSUE")
        elif scope=="AMOUNT_COLUMN_AND_FREQUENCY_ADDITIONAL_FEE_SOURCE_BINDING":
            label="AMOUNT_SOURCE_EVIDENCE_MISSING_OR_CONFLICTS" if old_amount_cases else "AMOUNT_QUEUE_NO_MATCHED_V11_ROW"
        elif scope=="OCR_CODE_NAME_UNIT_QTY_RATE_AMOUNT_AND_PAGE_ROW_CENSUS":
            if missing>0 or unparsable>0:
                label="MACHINE_DRAFT_FIELDS_MISSING_NEEDS_SECOND_OCR_CELL_AND_SOURCE_ROW"
            elif mismatch>0:
                label="MACHINE_DRAFT_AMOUNT_MISMATCH_NEEDS_SOURCE_PRICE_COMPONENT_CHECK"
            else:
                label="MACHINE_FIELDS_PRESENT_ARITHMETIC_ONLY_NOT_SOURCE_VERIFIED"
        else:raise ValueError("Unexpected other workgroup")
        counter[scope]+=1
        counter[label]+=1
        reports.append(dict(source_id=job["source_id"],page=job["page"],
          source_sha=job["source_sha"],page_key=job["page_key"],original_risk=job["risk_tier"],
          group=scope,original_draft_rows=len(checked),missing_required_fields=missing,
          primary_arithmetic_plausible=rounded,primary_arithmetic_unmatched=mismatch,
          source_numeric_unparsable=unparsable,
          existing_V11_known_arithmetic_exceptions=len(old_amount_cases),
          remaining_V13_held_OCR_rows_on_page=len(unresolved),
          isolated_error_retry_status=retry["status"] if retry else "",
          classification=label,
          original_PDF_complete_source_row_count_not_evaluated=True,
          original_image_new_recognition_not_completed_here=True,
          recommended_next_action=("SOURCE_IMAGE_INDEPENDENT_TEXT_READBACK_AND_PAGE_ROW_CENSUS"
                                   if label not in ("SOURCE_V13_HELD_COHORT_HAS_NO_CURRENT_REMAINING_ISSUE",)
                                   else "LOWER_PRIORITY_BLIND_SOURCE_VALIDATION"),
          cannot_automatically_publish_price=True))
    if len(reports)!=485:raise ValueError("Other 485 automatic analysis incomplete")
    writecsv(QA/"v14-other-485-page-automated-safety-triage.csv",reports)
    if rowrecords:writecsv(QA/"v14-primary-machine-draft-fields-on-high-risk-485-pages.csv",rowrecords)
    summary=dict(utc=datetime.now(timezone.utc).isoformat(),
        other_P0_P1_pages_processed=485,
        machine_draft_rows_covered=len(rowrecords),
        target_group_counts={s:counter[s] for s in (
          "OCR_CODE_NAME_UNIT_QTY_RATE_AMOUNT_AND_PAGE_ROW_CENSUS",
          "AMOUNT_COLUMN_AND_FREQUENCY_ADDITIONAL_FEE_SOURCE_BINDING",
          "V13_DUAL_OCR_RECONCILIATION_STILL_HELD_OR_NEWLY_STAGED",
          "RETRIED13_ORIGINAL_PDF_VISUAL_PAGE_TYPE_VERIFY")},
        classified_page_counts={k:v for k,v in counter.items() if k not in (
          "OCR_CODE_NAME_UNIT_QTY_RATE_AMOUNT_AND_PAGE_ROW_CENSUS",
          "AMOUNT_COLUMN_AND_FREQUENCY_ADDITIONAL_FEE_SOURCE_BINDING",
          "V13_DUAL_OCR_RECONCILIATION_STILL_HELD_OR_NEWLY_STAGED",
          "RETRIED13_ORIGINAL_PDF_VISUAL_PAGE_TYPE_VERIFY")},
        explicit_source_image_second_OCR_not_performed_for_this_485_set=True,
        source_truth_recall_not_certified=True,
        all_original_PDF_and_machine_V9_price_registry_unchanged=True)
    (QA/"v14-other-485-automated-safety-summary.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

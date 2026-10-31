"""V11 consolidate second-pass independent quality, rank whole source pages.

No registry writes. Keep evidence levels distinct: OCR pixel-and-arithmetic
suggestions versus assistant-inspected source-image samples versus RK approval.
"""
from __future__ import annotations
import csv,json
from collections import Counter,defaultdict
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
def csvread(name):
    with (QA/name).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))
def obj(name):
    return json.loads((QA/name).read_text("utf8"))
def savecsv(name,rows):
    if not rows:raise ValueError("No ranked review cases")
    path=QA/name
    with path.with_suffix(".tmp").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    path.with_suffix(".tmp").replace(path)
def run():
    screen=obj("V11-ZERO-DRAFT-SCREEN-SUMMARY.json")
    strict=obj("V11-ZERO-DRAFT-BOQ-STRICT-ROW-SUMMARY.json")
    image=obj("V11-900-ORIGINAL-IMAGE-BOQ-QUALITY-SUMMARY.json")
    amount=obj("V11-252-AMOUNT-FACTOR-AND-ROUNDING-SUMMARY.json")
    read8=obj("V11-EIGHT-PRINTED-PRICE-SOURCE-IMAGE-AI-READBACK.json")
    read4=obj("V11-BOQ-SOURCE-IMAGE-AI-SIX-ROW-SPOTCHECK.json")
    rowproof=csvread("V11-900-ORIGINAL-IMAGE-BOQ-ROW-EVIDENCE.csv")
    amountproof=csvread("V11-252-AMOUNT-FACTOR-AND-ROUNDING-TRIAGE.csv")
    if (screen["zero_machine_price_title_pages"],strict["arithmetic_consistent_same_row_OCR_proposals"],
        image["OCR_same_row_math_candidates"],amount["all_252_source_mismatch_cases"],
        read8["AI_visual_readback_corresponds_to_native_fields"],
        read4["selected_AI_visual_sample_rows"])!=(1542,900,900,252,8,6):
        raise ValueError("V11 second-pass audit inventory incomplete")
    by_page=defaultdict(list)
    for r in rowproof:by_page[(r["source_id"],int(r["source_pdf_page"]))].append(r)
    pageaudit=[]
    for (sid,page),data in by_page.items():
        cnt=Counter(x["risk_classification"] for x in data)
        strict_numeric=sum(x["numeric_ocr_source_and_rendering_strong"]=="TRUE" for x in data)
        names=sum(bool(x["item_name_ocr_fragment"].strip()) for x in data)
        original_source=data[0]["source_pdf"]
        pageaudit.append(dict(
            source_id=sid,source_pdf_page=page,
            machine_original_draft_count=0,independent_BOQ_rows_proposed=len(data),
            numeric_columns_and_OCR_image_evidence_strong=strict_numeric,
            original_item_name_OCR_present=names,
            missing_or_multiline_name=cnt["NAME_OMITTED_OR_MULTILINE"],
            unit_unreliable=cnt["UNIT_TEXT_UNRELIABLE"],
            item_code_untrusted=cnt["SHORT_OR_UNTRUSTED_ITEM_CODE"],
            original_pdf_path=original_source,
            printed_row_ids=";".join(x["printed_item_code"] for x in data[:10]),
            unique_source_pdf_SHA256=data[0]["source_sha256"],
            original_source_image_evidence_type="OCR source rendered JPEG SHA verified + cells ink",
            actual_all_printed_price_lines_checked=False,
            machine_values_not_formal_price=True))
    pageaudit.sort(key=lambda x:(-x["numeric_columns_and_OCR_image_evidence_strong"],
            -x["independent_BOQ_rows_proposed"],x["source_id"],x["source_pdf_page"]))
    savecsv("V11-REVIEW-RANKED-235-BOQ-ZERO-DRAFT-PAGES.csv",pageaudit)
    p0=[x for x in amountproof if x["V11_arithmetic_cause_triage"]=="P0_MISSING_ROW_BOUND_PRINTED_AMOUNT_EVIDENCE"]
    p0.sort(key=lambda x:(-abs(Decimal(x["delta_machine_amount_minus_product"])),x["source_id"],int(x["source_pdf_page"])))
    if len(p0)!=18:raise ValueError("18 source amount uncertainty cases not exact")
    savecsv("V11-P0-18-AMOUNT-SOURCE-UNBOUND.csv",p0)
    by_source=Counter(x["source_id"] for x in rowproof)
    summary=dict(utc=datetime.now(timezone.utc).isoformat(),
      machine_finished_pages_with_error_flag_still_frozen=13,
      machine_rows_frozen=9976,
      V9_prior_approved_price_items=0,
      evaluated_price_named_zero_draft_pages=1542,
      P0_price_header_money_numeric_risk_pages=362,
      independent_std_BOQ_numeric_table_pages_with_candidates=235,
      independently_examined_ocr_Boq_rows=900,
      unique_PDFs_with_new_zero_draft_Boq_proposals=40,
      image_and_origin_SHA_verified_numeric_strong=706,
      candidate_risk_classification=image["evidence_risk_groups"],
      visually_inspected_BOQ_rows_by_AI_only=6,
      eight_prior_native_price_rows_AI_source_image_corrob=8,
      arithmetic_exception_rows_reassessed=252,
      arithmetic_exception_cause=amount["reason_counts"],
      original_amount_row_correspondence_still_unbound=18,
      source_PDFs_most_zero_draft_candidates=dict(by_source.most_common(15)),
      reviewer_should_prioritize_source_pages_not_900_individual_rows=True,
      full_original_page_row_recall_or_accuracy_not_yet_certified=True,
      V9_candidate_queue_intentionally_not_modified_this_round=True,
      verified_publishable_prices=0,
      outputs=["V11-REVIEW-RANKED-235-BOQ-ZERO-DRAFT-PAGES.csv",
               "V11-P0-18-AMOUNT-SOURCE-UNBOUND.csv",
               "V11-900-ORIGINAL-IMAGE-BOQ-ROW-EVIDENCE.csv",
               "V11-252-AMOUNT-FACTOR-AND-ROUNDING-TRIAGE.csv",
               "V11-EIGHT-PRINTED-PRICE-SOURCE-IMAGE-AI-READBACK.json",
               "V11-BOQ-SOURCE-IMAGE-AI-SIX-ROW-SPOTCHECK.json"])
    (QA/"V11-CONSOLIDATED-QUALITY-RECHECK-SUMMARY.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

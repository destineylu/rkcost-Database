"""V13 reconcile all 294 historical held rows against the 57 new V9 proposals.

Exports 237 current unresolved rows; does not change the original immutable
V12 294 ledger, source PDFs, or OCR/registry databases.
"""
from __future__ import annotations
import csv,json
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone
from scripts.v13_stage_dualocr_57 import load,manifest_items,QA,hashfile

OUT=QA/"V13-237-UNRESOLVED-DUAL-OCR-SOURCE-REVIEW.csv"
SUMMARY=QA/"V13-294-V6-SECOND-OCR-SOURCE-RECONCILIATION.json"
def writecsv(path,rows):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    tmp.replace(path)
def run():
    prior,after=load()
    frozen={x["key"].rsplit(":",1)[-1] for x in manifest_items()}
    if len(frozen)!=57:raise ValueError("Not exactly 57 dual OCR eligible source lines")
    groups=Counter()
    remaining=[]
    for x in after:
        key=x["row_evidence_key"];p=prior[key]
        groups["code:"+x["item_code_agreement"]]+=1
        groups["unit:"+x["unit_agreement"]]+=1
        if key in frozen:
            groups["pending_V9_dualOCR"]+=1
            continue
        raw=dict(p)
        raw.update(V13_item_code_v6=x["v6_item_code_numeric"],
            V13_original_v6_text=x["v6_item_code_original_text"],
            V13_v6_item_code_score=x["v6_item_code_score"],
            V13_recognition_code_class=x["item_code_agreement"],
            V13_v6_unit_proposal=x["v6_unit_text"],
            V13_v6_unit_score=x["v6_unit_score"],
            V13_unit_agreement=x["unit_agreement"],
            V13_independent_unit_original_crop=x["unit_crop"],
            V13_independent_code_original_crop=x["code_crop"],
            V13_UNRESOLVED_REASON=(
                "V6_CODE_NOT_FOUR_FIELD_CORROBORATED" if x["item_code_agreement"]!="INDEPENDENT_12_DIGITS_AGREE"
                else "NUMERIC_NAME_UNIT_OR_PROVENANCE_REQUIRE_IMAGE_REVIEW"),
            V13_UNSTAGED_NOT_HUMAN_APPROVED="TRUE")
        remaining.append(raw)
    if len(remaining)!=237:raise ValueError("237 remain set diverged")
    if len({x["row_evidence_key"] for x in remaining})!=237:raise ValueError("Duplicate held case")
    remaining.sort(key=lambda x:(x["source_id"],int(x["source_pdf_page"]),float(x["printed_row_baseline_y"])))
    writecsv(OUT,remaining)
    data=dict(utc=datetime.now(timezone.utc).isoformat(),
      V12_initial_held_rows=294,independently_re_OCRed_by_PP_OCRv6=294,
      item_code_dual_12_digit_matches=groups["code:INDEPENDENT_12_DIGITS_AGREE"],
      item_code_2_engine_nonstandard_length_matches=groups["code:TWO_OCR_AGREE_NONSTANDARD_CODE_LENGTH"],
      OCRv6_cropped_code_unreadable=groups["code:V6_NO_RECOGNIZABLE_ITEM_CODE"],
      unit_OCR_2_engine_matches=groups["unit:TWO_OCR_UNIT_AGREE"],
      new_independent_source_unit_candidates=groups["unit:V6_UNIT_CANDIDATE_OLD_OCR_DISAGREES"],
      staged_V9_as_PENDING_this_batch=groups["pending_V9_dualOCR"],
      historical_other_V9_items_not_touched=True,
      remaining_unstaged=237,remaining_source_PDFs=len({r["source_id"] for r in remaining}),
      remaining_source_pages=len({(r["source_id"],r["source_pdf_page"]) for r in remaining}),
      old_294_historical_V12_ledger_unchanged=True,
      PP_OCRv6_weight_based_recognition_not_same_as_formal_source_truth=True,
      remaining_independent_second_text_and_layout_conflicts_require_further_audit=True,
      no_RK_human_approval_and_no_formal_price_release=True,
      CSV_SHA256=hashfile(OUT))
    SUMMARY.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(data,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

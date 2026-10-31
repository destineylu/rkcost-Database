"""Aggregate audited machine arithmetic + complete native-PDF text scan batches.

Audit manifests require exact, gapless coverage of all 3439 native-text
eligible pages. The results do not assert OCR success on raster-only pages
nor authorize publication of any machine price.
"""
from __future__ import annotations
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
import csv,json,re
from backend.workbench import v9_queue_store as v9

BASE=Path(__file__).resolve().parents[1]/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
OUT=BASE/"quality-precision-20261019"
SCAN_TOTAL=3439
PREFIX="native-source-crosscheck-summary-part-"

def loadcsv(path):
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))
def writecsv(path,rows,headers):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=headers,extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    tmp.replace(path)
def summaryjson(path,obj):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(path)

def run():
    root=json.loads((OUT/"machine-precision-preflight-summary.json").read_text("utf8"))
    files=sorted(OUT.glob(PREFIX+"*.json"))
    segments=[]
    count=Counter()
    all_evidence=[]
    errors=[]
    for p in files:
        data=json.loads(p.read_text("utf8"))
        a,b=int(data["native_text_selected_page_start"]),int(data["native_text_selected_page_end"])
        expect=f"part-{a:05d}-{b:05d}"
        if expect not in p.stem:raise ValueError("Native text audit part label invalid "+p.name)
        segments.append((a,b))
        for key in ("source_printed_line_arithmetic_evidence","source_numeric_triple_correlated",
                    "source_printed_price_lines_not_matched_to_machine",
                    "source_open_or_page_read_errors","inspected_pages"):
            count[key]+=data[key]
        cand=OUT/f"native-source-unmatched-priced-line-evidence-{expect}.csv"
        error=OUT/f"native-source-crosscheck-open-errors-{expect}.csv"
        cand_rows=loadcsv(cand);err_rows=loadcsv(error)
        if len(cand_rows)!=data["source_printed_price_lines_not_matched_to_machine"]:
            raise ValueError("Native source unmatched CSV count != part summary")
        if len(err_rows)!=data["source_open_or_page_read_errors"]:
            raise ValueError("Native source scan error CSV count != summary")
        all_evidence.extend(cand_rows);errors.extend(err_rows)
    segments.sort()
    pos=0
    for lo,hi in segments:
        if lo!=pos:raise ValueError(f"Source PDF QA batch gap or overlap: {pos} -> {lo}")
        pos=hi
    if pos!=SCAN_TOTAL or count["inspected_pages"]!=SCAN_TOTAL or errors:
        raise ValueError(f"Native text check incomplete: {pos}/{SCAN_TOTAL}, err={len(errors)}")
    dedup={}
    for row in all_evidence:
        k=(row["source_sha"],row["page"],row["printed_item_no"],row["source_text_line"])
        if k in dedup:raise ValueError("Duplicate source-native line across batches")
        dedup[k]=row
    if len(dedup)!=count["source_printed_price_lines_not_matched_to_machine"]:
        raise ValueError("Aggregated native price line count inconsistent")
    # V9 records that already have source evidence should not be imported a second time.
    existing={(r["source_sha"],str(r["page"]),str(r["original"].get("printed_ordinal")))
              for r in v9.listing(category="recovered")}
    for r in all_evidence:
        r["already_in_v9_review_queue"]=str((r["source_sha"],r["page"],r["printed_item_no"]) in existing).upper()
        r["do_not_mark_human_confirmed"]="TRUE"
        r["recommended_action"]=(
            "Compare original native source and existing V9 isolated case; DO NOT DUPLICATE"
            if r["already_in_v9_review_queue"]=="TRUE" else
            "Review original page, prove line item identity, then stage as price candidate if valid")
    unique_source_line=defaultdict(list)
    for r in all_evidence:
        unique_source_line[(r["source_id"],r["page"])].append(r)
    arithmetic=loadcsv(OUT/"independent-row-errors-and-missing-fields.csv")
    price_zero=loadcsv(OUT/"zero-draft-pages-to-triage.csv")
    failures=loadcsv(OUT/"processing-error-pages.csv")
    strict_rows=defaultdict(list);uncomparable=defaultdict(list)
    for r in arithmetic:
        key=(r["source_id"],r["page"])
        if "P0_STRICT_AMOUNT_DIFFERENCE" in r["risk"]:
            strict_rows[key].append(r)
        if "P1_PRICE_OR_QTY_NOT_NUMERIC" in r["risk"]:
            uncomparable[key].append(r)
    zero_map={(r["source_id"],r["page"]):r for r in price_zero}
    failure_map={(r["source_id"],r["page"]):r for r in failures}
    groupkeys=set(unique_source_line)|set(strict_rows)|set(uncomparable)|set(failure_map)
    groupkeys|={key for key,z in zero_map.items() if z["risk"]=="P1_PRICE_NAMED_ZERO_DRAFT"}
    grouped=[]
    for sid,page in groupkeys:
        src=unique_source_line.get((sid,page),[])
        first=src[0] if src else strict_rows.get((sid,page),[None])[0]
        if first is None:first=uncomparable.get((sid,page),[None])[0]
        if first is None:first=failure_map.get((sid,page)) or zero_map.get((sid,page))
        nonstaged=[r for r in src if r["already_in_v9_review_queue"]=="FALSE"]
        label=("P0_MACHINE_PROCESSING_ERROR" if (sid,page) in failure_map else
               "P0_NATIVE_PRINTED_PRICED_ITEMS_NOT_STAGED" if nonstaged else
               "P1_STRICT_MACHINE_AMOUNT_DIFFERENCE" if strict_rows.get((sid,page)) else
               "P2_NATIVE_MATCH_GAP_STAGED_IN_V9" if src else
               "P2_NUMERIC_FIELDS_NOT_COMPARABLE" if uncomparable.get((sid,page)) else
               "P3_ZERO_DRAFT_PRICE_NAMED_REVIEW")
        grouped.append(dict(priority=label,source_id=sid,page=page,
           source_pdf=first.get("source_pdf") or first.get("source_file") or "",
           source_native_price_unmatched_lines=len(src),
           unmatched_not_already_v9=len(nonstaged),
           unmatched_already_v9=len(src)-len(nonstaged),
           independent_strict_amount_difference_rows=len(strict_rows.get((sid,page),[])),
           not_comparable_numeric_draft_rows=len(uncomparable.get((sid,page),[])),
           processing_error=(sid,page) in failure_map,
           zero_machine_rows=(sid,page) in zero_map,
           requires_independent_original_visual_review=True))
    priority={"P0_MACHINE_PROCESSING_ERROR":0,"P0_NATIVE_PRINTED_PRICED_ITEMS_NOT_STAGED":1,
      "P1_STRICT_MACHINE_AMOUNT_DIFFERENCE":2,"P2_NATIVE_MATCH_GAP_STAGED_IN_V9":3,
      "P2_NUMERIC_FIELDS_NOT_COMPARABLE":4,"P3_ZERO_DRAFT_PRICE_NAMED_REVIEW":5}
    grouped.sort(key=lambda x:(priority[x["priority"]],-x["unmatched_not_already_v9"],
                              -x["independent_strict_amount_difference_rows"],x["source_id"],int(x["page"])))
    total_source_not_staged=sum(r["already_in_v9_review_queue"]=="FALSE" for r in all_evidence)
    totals_by_source=Counter(r["source_id"] for r in all_evidence if r["already_in_v9_review_queue"]=="FALSE")
    stats=dict(created_utc=datetime.now(timezone.utc).isoformat(),
        QA_stage="FULL_MACHINE_COMPLETE_NATIVE_TEXT_CROSSCHECK_COMPLETE_RASTER_VISUAL_PENDING",
        machine_pages=root["total_pages"],machine_sources=root["source_documents"],
        attempted_pages_complete=True,non_error_machine_pages=root["processed_without_error"],
        machine_error_pages=root["processing_error_pages"],
        machine_drafts=root["machine_row_drafts"],full_arithmetic=dict(root["independent_arithmetic"]),
        any_field_missing_draft_rows=root["field_completeness"]["rows_any_missing"],
        same_page_identical_draft_suspect_groups=root["identical_field_groups_on_same_source_page"],
        zero_machine_draft_pages=root["zero_draft_pages"],
        native_pdf_text_eligible_pages=SCAN_TOTAL,
        native_pdf_text_pages_all_checked=count["inspected_pages"],
        source_native_explicit_arith_price_lines_seen=count["source_printed_line_arithmetic_evidence"],
        printed_source_numeric_triple_matched_to_machine=count["source_numeric_triple_correlated"],
        source_native_not_matched_to_machine=len(all_evidence),
        source_native_already_staged_to_v9=len(all_evidence)-total_source_not_staged,
        source_native_unmatched_not_staged=total_source_not_staged,
        not_staged_native_by_source=dict(totals_by_source),
        native_source_page_groups_with_unmatched=len(unique_source_line),
        ranked_review_groups=len(grouped),
        native_source_text_read_failures=len(errors),
        raster_only_pages_not_source_visually_verified=True,
        underlying_price_page_recall=None,underlying_field_accuracy_rate=None,
        prior_blind_sample=dict(
           baseline="FROZEN_PRIOR_BLIND100_NOT_CURRENT_CORPUS_PROBABILITY_SCORE",
           AI_screened_priced_pages=78,AI_screened_priced_pages_with_zero_machine_rows=42,
           checked_machine_draft_rows=50,rows_with_wrong_or_missing_fields=19,
           sample_evaluable_field_match_rate=0.908,
           human_engineer_approved=False),
        original_machine_db_unmodified=True,formal_price_records_approved=0,
        files=dict(source_native_unmatched_csv=str(OUT/"ALL-native-source-unmatched-priced-lines.csv"),
                   high_priority_grouped_csv=str(OUT/"HIGH-PRIORITY-source-pages-review.csv"),
                   failed_pages_csv=str(OUT/"processing-error-pages.csv"),
                   arithmetic_and_missing_csv=str(OUT/"independent-row-errors-and-missing-fields.csv"),
                   price_named_zero_draft_csv=str(OUT/"zero-draft-pages-to-triage.csv")))
    writecsv(OUT/"ALL-native-source-unmatched-priced-lines.csv",all_evidence,
             list(all_evidence[0]) if all_evidence else ["source_id"])
    writecsv(OUT/"HIGH-PRIORITY-source-pages-review.csv",grouped,list(grouped[0]))
    summaryjson(OUT/"precision-quality-consolidated-summary.json",stats)
    print(json.dumps(stats,indent=2,ensure_ascii=False))
if __name__=="__main__":run()

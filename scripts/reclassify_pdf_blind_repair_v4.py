"""Read-only original-source classification of V3's 34 unresolved screened pages.

Keeps the original 100-page blind and first visual-screen categories immutable.
Distinguishes true bid-line candidates from schedule-level totals and
cost summaries, then highlights 2 source-backed candidates fixed in V4.
"""
from __future__ import annotations
import csv,json,hashlib,sqlite3,re
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
import pymupdf

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data/pdf-corpus-full-completion-01"
V3=DATA/"blind100-repair-v3-20261016"
V4=DATA/"blind100-repair-v4-20261016"
SOURCE=V3/"qa-reports/v3-residual-priced-review.csv"
RESULT=V4/"qa-reports/v4-reclassified-original-residual-34.csv"
SUMMARY=V4/"qa-reports/v4-reclassification-summary.json"
RECOVERED={("F3022",1),("F3292",1)}

def run():
    if RESULT.exists() or SUMMARY.exists():
        raise RuntimeError("Cannot overwrite frozen V4 classification output")
    src=list(csv.DictReader(SOURCE.open(encoding="utf-8-sig",newline="")))
    assert len(src)==34
    out=[];cnt=Counter()
    for r in src:
        k=(r["source_id"],int(r["page"]))
        image_source="OCR_STORED_SOURCE" if r["original_ocr_json"] else "PDF_NATIVE_PRINTED_TEXT"
        if r["original_ocr_json"]:
            ocr=Path(r["original_ocr_json"])
            assert ocr.is_file()
            tokens=json.loads(ocr.read_text(encoding="utf8")).get("rec_texts",[])
            rawtext="\n".join(tokens)
        else:
            with pymupdf.open(r["source_pdf"]) as pdf:
                rawtext=pdf[int(r["page"])-1].get_text()
        if "工程项目投标报价汇总表" in rawtext or "工程项目清单汇总表" in rawtext:
            kind="TENDER_OR_PROJECT_COST_SUMMARY"
            evidence="工程项目投标报价汇总表" if "工程项目投标报价汇总表" in rawtext else "工程项目清单汇总表"
        elif "总价措施项目" in rawtext:
            kind="MEASURES_COST_SUMMARY"
            evidence="总价措施项目"
        elif "维保费价格总计" in rawtext or "更换配件价格总计" in rawtext or "固定总价合同" in rawtext:
            kind="AGGREGATE_TOTAL_OR_PERIOD_FEE"
            evidence=next(x for x in ("维保费价格总计","更换配件价格总计","固定总价合同") if x in rawtext)
        else:
            kind="POTENTIAL_ITEMIZED_PRICE_DETAIL"
            evidence="No clearly printed aggregate-only project-cost heading found; review item/quantity/rate/amount source cells"
        status=("SOURCE_GRID_REPLAYED_IN_V4" if k in RECOVERED
                else "AWAITING_ROW_LEVEL_SOURCE_VERIFICATION" if kind=="POTENTIAL_ITEMIZED_PRICE_DETAIL"
                else "SEPARATE_AGGREGATE_EVIDENCE_NOT_UNIT_PRICE")
        data=dict(source_id=k[0],page=k[1],previous_screen=r["source_image_screen_type"],
             corrected_source_kind=kind,printed_heading_evidence=evidence,
             screen_evidence=image_source,classification_confidence="OCR_OR_NATIVE_HEADER_PLUS_PRIOR_PAGE_VISUAL_SCREEN",
             item_price_recovery_status=status,
             source_pdf=r["source_pdf"],source_ocr_json=r["original_ocr_json"],
             exact_independent_item_count="NOT_COUNTED",
             human_engineer_approved="FALSE")
        cnt[kind]+=1
        out.append(data)
    assert cnt==Counter({"TENDER_OR_PROJECT_COST_SUMMARY":14,
                         "MEASURES_COST_SUMMARY":2,
                         "AGGREGATE_TOTAL_OR_PERIOD_FEE":2,
                         "POTENTIAL_ITEMIZED_PRICE_DETAIL":16}),cnt
    assert sum(x["item_price_recovery_status"]=="SOURCE_GRID_REPLAYED_IN_V4" for x in out)==2
    V4.joinpath("qa-reports").mkdir(parents=True,exist_ok=True)
    with RESULT.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
    summary=dict(time_utc=datetime.now(timezone.utc).isoformat(),
      classification_source="Preserved source-PDF/native text and source-page OCR heading + previous AI image screening",
      prior_34_screened_zero_price_pages=34,
      category_counts=dict(cnt),
      recategorized_non_itemized_summaries=18,
      possible_itemized_price_pages=16,
      replayed_itemized_price_pages_in_v4=2,
      remaining_potential_itemized_price_pages_without_rows=14,
      historical_100_page_blind_result_unchanged=True,
      original_page_type_screen_kept=True,
      row_level_recall=None,
      price_accuracy_estimate=None,
      image_based_human_signoff=False,
      note="Summary-only pages may still contain cost evidence; exclude from purchasing line-item recall denominator but retain separately. Remaining 14 pages need high-resolution source-cell confirmation.",
      source_v3_residual_csv_sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest())
    SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__":run()

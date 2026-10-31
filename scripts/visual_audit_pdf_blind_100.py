"""Freeze source-image-assisted blind-100 QA observations.

The machine output and 100-page source selection are NOT modified.
This visual review was done only AFTER machine execution, against a
PRE-FROZEN independent selection and evaluation schema. AI source-image
checks are not an expert human sign-off and do not authorize promotion.
"""
from __future__ import annotations
import csv,hashlib,json
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01/qa-reports/blind-100-frozen-20261015/evaluation-results"
SOURCE=QA/"price-50-review.csv"
PAGES=QA/"pages-100-review.csv"
REPORT=QA/"source-image-audit-20261016"
FIELDS=["item_name","unit","quantity","unit_price","amount"]

# Ordered, immutable sample indices BLIND100-001..050.
# C: clear source image agrees; E: wrong printed value/binding;
# M: printed field exists but draft is blank.
MARKS=[
"CCCCM","CCCCC","CCCCE","CCCCE","ECCCM",
"CCCCC","CCCCM","CCCCC","CCCCE","CCCCM",
"CCCCC","CCCCM","CCCCC","ECCCE","ECCCM",
"CCCCC","CCCCC","CCCCE","ECCCM","CCCCC",
"CCCCC","CCCCE","CCCCM","CCCCC","CCCCC",
"CCCCE","CCCCC","CCCCC","ECCCC","CCCCC",
"CCCCC","CCCCC","CCCCC","ECCCC","CCCCC",
"CCCCC","CCCCC","ECCCC","CCCCC","CCCCC",
"CCCCC","CCCCC","CCCCC","CCCCC","CCCCC",
"CCCCC","CCCCC","CCCCC","CCCCC","ECCCC"]
NOTES={
 1:"The source line clearly prints 合价600.00; native draft amount blank.",
 3:"The source prints 保温 3米 ×65=195.00; OCR value 吉195.00 includes stamp noise.",
 4:"Source prints 3071.2 for 1396×2.2; OCR clipped to 307.",
 5:"Source multi-line item starts B座B3层安全岛的拆除; machine omits opening phrase and source amount 11246.10.",
 7:"Source amount for 电动阀供应及安装 is 4160.00; draft amount blank.",
 9:"Source prints 3071.2; OCR clipped to 307.",
 10:"Source 机柜 1个×900=900.00; draft amount blank.",
 12:"Source 原电动阀拆除 1台×310=310.00; draft amount blank.",
 14:"Machine merged next item name into current row and read 35000700 instead of printed 35000.00.",
 15:"Printed item is 措施费; machine name contaminated by adjacent 门洞收口. Printed amount 300.00 missing.",
 18:"F3057 amount clipped to 30; source displays 3071.2, stamp overlaps amount cell.",
 19:"Source item begins 恢复不锈钢装饰条（耐候胶粘贴）; machine misses opening phrase. Printed amount 1550.00 omitted.",
 22:"11×35.25 printed amount 387.75; OCR value 387 is truncated.",
 23:"Source 垃圾清运费 1次×2500=2500; amount omitted.",
 26:"Source 泄水 1项×1000=1000; OCR reads 000.",
 29:"Original name 排水沟篦子安装; draft appends 子大样图 from technical description.",
 34:"Original item-name cell 铸铁排水篦子翻新; draft merges 1.规格:600*300 from separate spec column.",
 38:"Draft binds left-side group heading B座影院空调机 as item name; correct printed item at rate2700 is 电动密闭风阀阀体采购.",
 50:"Draft binds left-side B座7层AHU-07 group heading; printed priced item at rate1380 is DDC箱采购.",
}
# Source-page visual screening categories: priced-detail P, standalone unit-
# price component analysis B, aggregate-only S, cover C, technical/no unit
# price X. STRUCTURED pages are priced-detail evidence by row extracts and
# original images; the set below explicitly classifies the 64 zero-row pages.
COVERS={6,10,13,23,30,33,45,53,55,63,77,89,91}
SUMMARY={15,38,74,80}
PRICE_BASIS={3}
TECHNICAL={37,42,43,58}
# 64 minus 13 minus 4 minus 1 minus 4 = 42 priced detail pages
# with ZERO extracted rows.
LOW_CONFIDENCE_PAGE_CLASS={1,4,12,16,19,20,22,24,29,31,34,36,
                            40,46,47,48,54,56,59,60,64,66,69,71,72,
                            76,78,82,83,88,90,92,97,98,99,100}

def run():
    REPORT.mkdir(exist_ok=True)
    with SOURCE.open(encoding="utf-8-sig",newline="") as f:
        price=list(csv.DictReader(f))
    with PAGES.open(encoding="utf-8-sig",newline="") as f:
        pages=list(csv.DictReader(f))
    assert len(price)==50 and len(pages)==100 and len(MARKS)==50
    assert all(len(s)==5 and set(s)<={"C","E","M","N","U"} for s in MARKS)
    visual=[]
    stats=Counter()
    for i,(row,mark) in enumerate(zip(price,MARKS),1):
        assert row["sample_id"]==f"BLIND100-{i:03d}",(i,row["sample_id"])
        im=QA/"source-image-evidence"/f"{i:03d}.jpg"
        assert im.is_file(),im
        data=dict(row)
        for field,label in zip(FIELDS,mark):
            data["visual_"+field]=label
            stats[f"field_{label}"]+=1
        data.update(
            visual_notes=NOTES.get(i,"Printed fields visually agree with source-image row crop; does not establish price-basis comparability across contracts."),
            actual_source_image_crop=str(im),
            checked_by="AI_ASSISTED_SOURCE_IMAGE_NOT_HUMAN_SIGNOFF",
            business_approved="FALSE",
            all_evaluable_fields_correct=str(all(x in ("C","N") for x in mark)).upper(),
            image_evidence_status="SOURCE_IMAGE_CROP_REVIEWED")
        if any(x in "EM" for x in mark):
            stats["rows_with_bad_or_missing_fields"]+=1
        else:stats["rows_without_observed_field_error"]+=1
        visual.append(data)
    with (REPORT/"visual-price-50.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(visual[0]));w.writeheader();w.writerows(visual)
    page_visual=[]
    kinds=Counter()
    for i,p in enumerate(pages,1):
        if p["status"]=="STRUCTURED":
            kind="PRICED_DETAIL"
        elif i in COVERS:
            kind="COVER_OR_INTRO"
        elif i in SUMMARY:
            kind="TOTAL_SUMMARY_NOT_LINE_ITEM"
        elif i in PRICE_BASIS:
            kind="COMPOSITE_UNIT_RATE_ANALYSIS"
        elif i in TECHNICAL:
            kind="TECHNICAL_OR_SCHEDULE_NOT_PRICED"
        else:
            kind="PRICED_DETAIL"
        kinds[kind]+=1
        item=dict(p)
        item["source_image_page_type"]=kind
        item["page_type_screening_basis"]="AI_ASSISTED_ORIGINAL_PDF_PAGE_IMAGE"
        item["confidence"]="SCREENING_NEEDS_SPOT_HIGH_RES" if i in LOW_CONFIDENCE_PAGE_CLASS else "SCREENING_VISUAL"
        item["screening_notes"]=(
            "Visible quote/price-detail table but no machine price row; requires row-level recovery review."
            if kind=="PRICED_DETAIL" and p["status"]=="REVIEW_REQUIRED" else
            "Source image contains table and draft rows; source row-level accuracy separately sampled."
            if kind=="PRICED_DETAIL" else
            "This page is not assessed as an ordinary priced-detail table; may still carry a total, composite rate or nonpriced evidence.")
        item["visible_priced_row_count_exact"]=("" if p["status"]=="REVIEW_REQUIRED"
                else "NOT_INDEPENDENTLY_COUNTED")
        item["human_signoff"]="FALSE"
        page_visual.append(item)
    assert kinds["PRICED_DETAIL"]+kinds["COVER_OR_INTRO"]+kinds["TOTAL_SUMMARY_NOT_LINE_ITEM"]+kinds["COMPOSITE_UNIT_RATE_ANALYSIS"]+kinds["TECHNICAL_OR_SCHEDULE_NOT_PRICED"]==100
    missed=[x for x in page_visual if x["source_image_page_type"]=="PRICED_DETAIL"
            and x["status"]!="STRUCTURED"]
    with (REPORT/"visual-page-100.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(page_visual[0]));w.writeheader();w.writerows(page_visual)
    with (REPORT/"missed-priced-pages.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(page_visual[0]));w.writeheader();w.writerows(missed)
    evalfields=stats["field_C"]+stats["field_E"]+stats["field_M"]
    summary={
       "blind_selection_frozen_before_processing":True,
       "page_count":100,
       "page_classification":dict(kinds),
       "source_image_screening_not_human_signoff":True,
       "priced_detail_pages_visible_in_source":kinds["PRICED_DETAIL"],
       "priced_detail_pages_with_machine_rows":kinds["PRICED_DETAIL"]-len(missed),
       "priced_detail_pages_missed_entirely":len(missed),
       "priced_page_coverage_screening_estimate":round((kinds["PRICED_DETAIL"]-len(missed))/kinds["PRICED_DETAIL"],4),
       "visible_row_missing_count_exact":None,
       "row_level_recall_estimate":None,
       "page_review_low_confidence_needs_high_res_count":len(LOW_CONFIDENCE_PAGE_CLASS),
       "price_sample_rows":50,
       "price_sample_source_count":len({x["source_id"] for x in price}),
       "sample_field_count":250,
       "field_status_counts":{code:stats["field_"+code] for code in ["C","E","M","N","U"]},
       "evaluable_fields":evalfields,
       "sample_evaluable_field_match_rate":round(stats["field_C"]/evalfields,4),
       "sample_rows_without_observed_field_error":stats["rows_without_observed_field_error"],
       "sample_rows_with_wrong_or_missing_field":stats["rows_with_bad_or_missing_fields"],
       "quality_target_field_match_rate":.95,
       "quality_target_met_in_blind_sample":stats["field_C"]/evalfields>=.95,
       "sample_method":"Frozen stratified OCR/native/arithmetic-state sample, max 3 rows per source, not a probability sample of all source rows",
       "interpretation":"AI-assisted original-image QA, not independent engineer review, not human approval, not a whole-corpus accuracy estimate",
       "machine_output_unchanged":True,
       "machine_business_promotion":0,
       "price_sample_sha256":hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
       "page_sample_sha256":hashlib.sha256(PAGES.read_bytes()).hexdigest(),
       "generated_utc":datetime.now(timezone.utc).isoformat()
    }
    (REPORT/"visual-evaluation-summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__":run()

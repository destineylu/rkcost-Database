"""17-page exception cohort: read-only auditable disposition report.

Hardcoded source IDs/classification are QA evidence only. They NEVER change
production extraction rules or promote business-price records.
"""
from pathlib import Path
from collections import Counter
import csv
import json
import sqlite3
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01/qa-reports"
DB=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01/machine-drafts.sqlite3"

CASES=[
 ("F3341","RECOVERED_MACHINE_DRAFTS","ROTATED_90_CONTROLLER","1 row; 30台×1480=44400; screenshot consistent; OCR noise retained"),
 ("F3478","RECOVERED_MACHINE_DRAFTS","SERVICE_COUNT_NO_UNIT_COLUMN","1 maintenance row; original 32000 and discounted final 30000 must stay distinct"),
 ("F3385","SUMMARY_ONLY_NOT_PRICE_ROWS","TENDER_TOTAL_COVER","Tender summary 153092.43; no quantity/unit-price row"),
 ("F3281","RECOVERED_MACHINE_DRAFTS","KG_MONTHLY_QUANTITY","5 material rows; monthly sum 3465; packaging and monthly kg are different"),
 ("F3067","SUMMARY_ONLY_NOT_PRICE_ROWS","BUDGET_COVER","Cost summary 175089.29; no item-level quantity/price"),
 ("F3284","RECOVERED_MACHINE_DRAFTS","ITEM_FROM_COMPOUND_HEADER","31 doors at printed unit rate 8776.68; amount obscured/absent in OCR, left null"),
 ("F3494","COMPLEX_STILL_REVIEW","MULTI_COMPONENT_BATTERY_PRICE","Two battery specifications and several component rates; no printed unit heading; do not guess unit/stage"),
 ("F3268","SUMMARY_ONLY_NOT_PRICE_ROWS","TENDER_COVER_NO_PRICE","Cover-only page, no reliable itemized figures"),
 ("F3490","COMPLEX_STILL_REVIEW","VENDOR_COMPARISON","32 original audit drafts lack unit/vendor-stage; no reliable price row"),
 ("F3052","SUMMARY_ONLY_NOT_PRICE_ROWS","TENDER_TOTAL_COVER","Tender sum 51460.11; not per-item price"),
 ("F2998","COMPLEX_STILL_REVIEW","GROUPED_CYLINDER_FILL","Cylinder IDs vs group quote amounts; cannot bind each numeric amount to an individual cylinder"),
 ("F3409","SUMMARY_ONLY_NOT_PRICE_ROWS","FEES_AND_TAX_SUMMARY","Project cost subtotal + measures + VAT; no item unit prices"),
 ("F3316","SUMMARY_ONLY_NOT_PRICE_ROWS","ANNUAL_SERVICE_PRICE","Annual service labor 184000 and special daywork rates in remarks; not a BOQ row"),
 ("F3277","SUMMARY_ONLY_NOT_PRICE_ROWS","ROTATED_90_AGGREGATE","Original sideways; rotated OCR shows 63000 + 97000 = 160000; fee summary not unit price"),
 ("F3370","RECOVERED_MACHINE_DRAFTS","VERTICAL_QUANTITY_AND_UNIT","6 charger/project rows recovered; multiline items retain OCR-review status; other page items may remain"),
 ("F3163","RECOVERED_MACHINE_DRAFTS","ROTATED_90_PUMP_COMPOSITE","3 pump rates/amounts using explicit comprehensive unit price after rotation"),
 ("F1473","RECOVERED_MACHINE_DRAFTS","INSULATION_LONG_REMARKS","4 rows, one OCR nonnumeric unit-price still INVALID_NUMBER; not approved"),
]


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    rows=[]
    for sid,category,issue,decision in CASES:
        p=c.execute("""select * from machine_page_checkpoint where source_id=? and page_number=1""",(sid,)).fetchone()
        if p is None:raise RuntimeError(f"missing source {sid}")
        d=c.execute("select source_path from source_documents where sha=?",(p["source_sha256"],)).fetchone()
        drafts=list(c.execute("""select arithmetic_status,review_status,quantity,unit_price,amount,item_name
                                 from machine_row_drafts where page_key=?""",(p["page_key"],)))
        counts=Counter(x["arithmetic_status"] for x in drafts)
        rows.append({
            "source_id":sid,"page_number":1,
            "original_issue_type":issue,"qa_disposition":category,
            "current_machine_page_status":p["status"],"machine_drafts":len(drafts),
            "machine_arithmetic_pass":counts["PASS"],
            "machine_arithmetic_mismatch":counts["MISMATCH"],
            "machine_arithmetic_invalid":counts["INVALID_NUMBER"],
            "machine_arithmetic_not_evaluated":counts["NOT_EVALUATED"],
            "ocr_method":p["method"],"ocr_image":p["image_path"] or "",
            "ocr_json":p["ocr_json"] or "",
            "source_pdf":str(ROOT/d["source_path"]),
            "source_sha256":p["source_sha256"],
            "disposition_evidence_and_residual_risks":decision,
            "human_business_price_approval":False,
            "requires_price_visual_review":True
        })
    fields=list(rows[0])
    with (OUT/"exception-17-disposition.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    (OUT/"exception-17-disposition.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf8")
    cats=Counter(x["qa_disposition"] for x in rows)
    metrics={
        "generated_at_utc":datetime.now(timezone.utc).isoformat(),
        "source_count":len(rows),"cohort_disposition":dict(cats),
        "cohort_machine_drafts":sum(x["machine_drafts"] for x in rows),
        "cohort_machine_pass":sum(x["machine_arithmetic_pass"] for x in rows),
        "cohort_pages_structured":sum(x["current_machine_page_status"]=="STRUCTURED" for x in rows),
        "cohort_pages_review":sum(x["current_machine_page_status"]=="REVIEW_REQUIRED" for x in rows),
        "total_machine_checkpoints":c.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
        "total_machine_drafts":c.execute("select count(*) from machine_row_drafts").fetchone()[0],
        "all_data_machine_only":True,
        "approval_count_added":0,
        "db_integrity":c.execute("pragma integrity_check").fetchone()[0],
        "foreign_key_error_count":len(c.execute("pragma foreign_key_check").fetchall())
    }
    (OUT/"exception-17-metrics.json").write_text(json.dumps(metrics,ensure_ascii=False,indent=2),encoding="utf8")
    c.close()
    print(json.dumps(metrics,ensure_ascii=False,indent=2))


if __name__=="__main__":
    run()

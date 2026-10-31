"""Persist only three image-inspected original-PDF price-line misses.

This is an AI-assisted visual audit of three selected pages, not a human
engineer signoff and not the frozen 100-page blind performance score.
"""
from __future__ import annotations
import csv,hashlib,json,sqlite3
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import DATA,ROOT,sha256
COHORT=DATA/"blind100-unseen-after-v8-20261016"
LEDGER=COHORT/"human-source-visual-review/all-100-pages-visual-ledger.csv"
OUT=COHORT/"human-source-visual-review/preliminary-three-image-checked-zero-row-misses.json"
ROWOUT=COHORT/"human-source-visual-review/preliminary-three-image-checked-zero-row-misses.csv"
DB=COHORT/"run/machine-drafts.sqlite3"
IMDIR=COHORT/"human-source-visual-review/source-visual-overview/high-risk-pages"
EVIDENCE=[
 dict(source_id="F3014",page=1,source_item_line_count_AI_visual=2,
     machine_drafts=0,
     printed_lines="维修费 3台 × 1300.00 = 3900.00；SKF轴承 6310 2RS1/C3 6盘 × 350.00 = 2100.00",
     source_line_amount_sum="6000.00",
     excluded_summary="13%税金780.00；合计6780.00",
     basis="Print source raster visibly contains an itemized grid with name, qty-unit, rate and amount"),
 dict(source_id="F0919",page=1,source_item_line_count_AI_visual=6,
     machine_drafts=0,
     printed_lines="1.1 Low cabinet 13.5 Lm × 1736 = 23436; 1.2 stone top 13.5 Lm × 1750 = 23625; 1.3 frosted glass top 13.5 Lm × 288 = 3888; 1.4 stone countertop 10 Nos × 450 = 4500; 1.5 basin faucet installation 10 Nos × 150 = 1500; 1.6 transport fee 1 Sum × 1200 = 1200",
     source_line_amount_sum="58149.00",
     excluded_summary="Section A subtotal 58149.00; Section B 9% VAT 5233.41; Grand total 63382.41",
     basis="Bilingual source raster distinctly prints unit/quantity/unit price/amount fields in six item lines"),
 dict(source_id="F2891",page=1,source_item_line_count_AI_visual=14,
     machine_drafts=0,
     printed_lines="Source printed bill items No.1–14, from original electric-heating demolition through finished-goods protection; each has qty, unit, unit-rate and printed extended amount",
     source_line_amount_sum="23467.60",
     excluded_summary="No.15 subtotal 23467.60; No.16 management fee; No.17 tax; No.18 contract sum; No.19 discount",
     basis="14 distinct printed line-item ordinals and independent qty/rate/amount columns visible in source raster")
]
def run():
    for p in (OUT,ROWOUT):
        if p.exists():raise RuntimeError("Preliminary visual audit already exists, do not overwrite")
    pages={r["source_id"]:r for r in csv.DictReader(LEDGER.open(encoding="utf-8-sig",newline=""))}
    db=sqlite3.connect(DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    rows=[]
    try:
        for item in EVIDENCE:
            sid=item["source_id"]
            p=pages[sid]
            assert p["machine_status"]=="REVIEW_REQUIRED" and int(p["machine_drafts"])==0
            sha=p["source_sha256"]
            assert sha256(Path(p["source_pdf_path"]))==sha
            d=db.execute("select count(*) from machine_row_drafts where source_id=? and page_number=1",(sid,)).fetchone()[0]
            assert d==0
            c=db.execute("select ocr_json from machine_page_checkpoint where source_id=? and page_number=1",(sid,)).fetchone()
            assert c and c[0]
            im=IMDIR/(sid+"-source.jpg")
            assert im.is_file()
            record=dict(item,
                original_pdf_path=p["source_pdf_path"],
                original_pdf_sha256=sha,
                source_OCR_json_path=c[0],source_OCR_json_sha256=sha256(Path(c[0])),
                original_pdf_first_page_render=str(im),render_sha256=sha256(im),
                review_basis="AI_ASSISTED_ORIGINAL_PDF_IMAGE_INSPECTION_NOT_ENGINEER_SIGNOFF",
                human_engineer_signoff=False,business_prices_approved=0,
                source_item_count_applies_to_THIS_PAGE_ONLY=True)
            rows.append(record)
    finally:db.close()
    assert sum(r["source_item_line_count_AI_visual"] for r in rows)==22
    report=dict(verified_utc=datetime.now(timezone.utc).isoformat(),
      audit_stage="PARTIAL_SOURCE_VISUAL_TRIAGE_NOT_A_FULL_100_PAGE_ACCURACY_EVALUATION",
      source_pages_ai_image_inspected=3,source_line_misses_at_least=22,
      unreviewed_source_pages=97,
      zero_machine_draft_on_all_three=True,
      machine_row_extraction_false_negative_evidence=True,
      source_accuracy_target_95_percent_not_yet_evaluated=True,
      field_sample_23_not_50_due_to_max_2_per_source_rule=True,
      comments="Never extrapolate these three page counts to the whole cohort. Original PDF and OCR remain frozen. Summaries/fees excluded from ordinary price line counts.",
      selection_sha256=sha256(COHORT/"selection.json"),
      evaluation_rules_sha256=sha256(COHORT/"evaluation-rules.json"),
      rows=rows)
    OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    with ROWOUT.open("x",encoding="utf-8-sig",newline="") as stream:
        w=csv.DictWriter(stream,fieldnames=list(rows[0]))
        w.writeheader();w.writerows(rows)
    print(json.dumps(dict(status="PARTIAL_SOURCE_IMAGE_AUDIT_WRITTEN",
       pages=3,printed_source_lines_missed=22,all_source_and_evidence_shas_verified=True,
       human_price_approval=0,accuracy_score=None,
       json=str(OUT),csv=str(ROWOUT)),ensure_ascii=False,indent=2))
if __name__=="__main__":run()

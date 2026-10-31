"""Unseen 100-PDF blind: source OCR triage of ZERO-ROW pages.

Risk is a machine-only prioritization, never a finding of actual row recall.
Confirmed misses remain a separate AI source-image-reviewed evidence layer.
Immutable run DB, source OCR, freeze manifest, scoring rubric are read-only.
"""
from __future__ import annotations
import csv,json,sqlite3
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
from run_pdf_corpus_full import DATA,sha256,ROOT
BASE=DATA/"blind100-unseen-after-v8-20261016"
LEDGER=BASE/"human-source-visual-review/all-100-pages-visual-ledger.csv"
CONF=BASE/"human-source-visual-review/preliminary-three-image-checked-zero-row-misses.json"
DB=BASE/"run/machine-drafts.sqlite3"
OUT=BASE/"human-source-visual-review/all-zero-row-pages-preliminary-risk-queue.csv"
SUM=BASE/"human-source-visual-review/zero-row-risk-queue-summary.json"
def do():
    if OUT.exists() or SUM.exists():
        raise RuntimeError("Triage report already exists, do not overwrite")
    allpages=list(csv.DictReader(LEDGER.open(encoding="utf-8-sig",newline="")))
    seen={x["source_id"]:x for x in json.loads(CONF.read_text("utf8"))["rows"]}
    db=sqlite3.connect(DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    db.row_factory=sqlite3.Row
    zeros=[]
    for pg in allpages:
        if int(pg["machine_drafts"])!=0:continue
        cp=db.execute("select * from machine_page_checkpoint where source_id=? and page_number=?",
             (pg["source_id"],int(pg["pdf_page_1based"]))).fetchone()
        assert cp and cp["draft_count"]==0
        ocr=json.loads(Path(cp["ocr_json"]).read_text("utf8")) if cp["ocr_json"] else {}
        texts=[str(z) for z in ocr.get("rec_texts",[])]
        def anycontains(options):
            return any(any(term.lower() in t.lower() for term in options) for t in texts)
        signs=dict(qty=anycontains(("数量","工程量","Qty","数量(台)")),
              rate=anycontains(("单价","综合单价","Unit Price","报价金额")),
              amount=anycontains(("合价","金额","Amount","Amt.RMB","总价")),
              title=anycontains(("报价单","报价表","施工内容","Quoted","Quotation")),
              item=anycontains(("施工内容","材料名称","产品","Description","配件")))
        header_triad=signs["qty"] and signs["rate"] and signs["amount"]
        confirmed=pg["source_id"] in seen
        fname=Path(pg["source_pdf_path"]).stem.lower()
        quote_in_filename=any(z in fname for z in ("报价","价格","清单","单价","quote","quotation"))
        if confirmed:
            category="IMAGE_INSPECTED_SOURCE_ITEM_MISS"
            priority=0
        elif header_triad:
            category="OCR_POTENTIAL_ITEMIZED_TABULAR_PRICING_NEEDS_IMAGE_CHECK"
            priority=1
        elif quote_in_filename and (signs["amount"] or signs["rate"]):
            category="QUOTE_NAMED_SOURCE_HAS_PRICE_TERMS_NEEDS_IMAGE_CHECK"
            priority=2
        elif signs["title"] or signs["rate"]:
            category="QUOTE_OR_PRICE_TERMS_UNVERIFIED"
            priority=3
        else:
            category="INSUFFICIENT_OCR_PRICE_EVIDENCE_NEEDS_PAGE_CLASSIFICATION"
            priority=4
        zeros.append(dict(priority=priority,source_id=pg["source_id"],
          source_sha256=pg["source_sha256"],source_pdf_path=pg["source_pdf_path"],
          source_first_page=int(pg["pdf_page_1based"]),
          machine_status=cp["status"],machine_price_rows=0,
          ocr_token_count=len(texts),
          ocr_qty_terms=signs["qty"],ocr_rate_terms=signs["rate"],
          ocr_amount_terms=signs["amount"],ocr_price_quote_title_terms=signs["title"],
          filename_quote_keyword=quote_in_filename,ocr_three_header_family=header_triad,
          source_image_verified=confirmed,
          source_image_ai_independently_seen=confirmed,
          source_item_line_misses_verified_on_this_page=seen[pg["source_id"]]["source_item_line_count_AI_visual"] if confirmed else "",
          review_category=category,
          independent_engineer_approval=False,
          source_OCR_json_path=cp["ocr_json"],
          source_image_path=cp["image_path"],
          review_comment=("SOURCE_PDF_PIXELS_AND_QUOTE_ROWS_CONFIRMED" if confirmed else
                         "MACHINE_ONLY_OCR_SIGNALS_NOT_A_CONFIRMED_PRICE_MISS")))
    db.close()
    assert len(zeros)==87 and sum(bool(r["source_image_verified"]) for r in zeros)==3
    zeros.sort(key=lambda r:(r["priority"],r["source_id"]))
    with OUT.open("x",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(zeros[0]));w.writeheader();w.writerows(zeros)
    counts=Counter(x["review_category"] for x in zeros)
    summary=dict(generated_utc=datetime.now(timezone.utc).isoformat(),
       method="MACHINE_OCR_KEYWORD_TRIAGE_PLUS_3_AI_VISUALLY_INSPECTED_PDF_SOURCE_IMAGES",
       original_100_page_frozen_source_run_complete=True,
       zero_machine_row_pages=87,source_image_confirmed_zero_row_miss_pages=3,
       source_image_confirmed_missed_printed_line_items=22,
       other_unconfirmed_zero_row_pages=84,
       no_overall_recall_score_yet=True,
       priority_breakdown=dict(counts),
       frozen_cohort_sha=sha256(BASE/"selection.json"),
       original_visual_review_ledger_sha=sha256(LEDGER),
       detail_csv_sha256=sha256(OUT))
    SUM.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":do()

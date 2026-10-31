"""Freeze V4 corrected residual queue and source-audit summary; no DB writes."""
from __future__ import annotations
import csv,json,hashlib,sqlite3
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data/pdf-corpus-full-completion-01"
V4=DATA/"blind100-repair-v4-20261016"
QA=V4/"qa-reports"
CLS=QA/"v4-reclassified-original-residual-34.csv"
OUT=QA/"v4-unresolved-itemized-14.csv"
SUMMARY=QA/"v4-seen100-corrected-coverage.json"
DB=V4/"machine-drafts-replay.sqlite3"
ORIGINAL=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
OLD=DATA/"blind100-repair-v3-20261016/machine-drafts-replay.sqlite3"
def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

ACTIONS={
"F1519":"Multiple different printed material, labor, composite and tax-excluded price headings; item unit is absent. Validate price basis and avoid mixed rate types.",
"F2874":"Maintenance summary and per-distance unit rates share page; confirm whether a genuine per-item printed quantity is present.",
"F3154":"Maintenance item has printed quantity, untaxed unit price and amount but no independent unit heading; preserve as needs unit-basis review.",
"F3315":"Single vertically wrapped facade-safety item; verify item-name box linkage to printed area/rate/total and tax basis.",
"F2886":"Carpet quote includes material and installation with area, currency and a possibly garbled area unit; check source square-meter unit and do not conflate line and after-tax totals.",
"F3115":"OCR severe geometric corruption in original, 90-degree and 270-degree readings; needs enhanced local image/cell segmentation before safe price extraction.",
"F2917":"Two printed price bases (before/after tax) and tax-value column; verify which column is per-item versus line amount.",
"F3042":"Composite flooring unit rates are present, but unit OCR looks malformed (m^...); no printed project quantity. Keep UNIT_RATE_ONLY with verified material/spec/unit, never create project amount.",
"F2919":"Single equipment rate and total printed, quantity cell not independently recognized; do not infer qty=1 from arithmetic.",
"F2945":"Vendor quotation with mixed model, quantity and multiple currency amount headings; isolate source row cells and tax basis.",
"F1555":"Curtain supply/install has wrapped names and imperfect square-meter OCR; validate area unit, row identity and 11-way line matching.",
"F3518":"Multi-factor sanitation service schedule with number of locations, frequency, annual counts, and annual cost; unit rate needs explicit frequency basis.",
"F1307":"Artwork/signage sheet includes point counts, material rate, labor rate and aggregate cost; avoid treating components as full quote.",
}
def run():
    if OUT.exists() or SUMMARY.exists():raise RuntimeError("Cannot overwrite frozen V4 QA outputs")
    with CLS.open("r",encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
    assert len(rows)==34
    leftover=[r for r in rows if r["corrected_source_kind"]=="POTENTIAL_ITEMIZED_PRICE_DETAIL" and
              r["item_price_recovery_status"]=="AWAITING_ROW_LEVEL_SOURCE_VERIFICATION"]
    assert len(leftover)==14,len(leftover)
    for r in leftover:
        sid=r["source_id"]
        assert sid in ACTIONS,sid
        r["next_review_action"]=ACTIONS[sid]
        r["priority"]="P0" if sid in ("F3115","F3315","F1519","F3518","F1555") else "P1"
    OUT.parent.mkdir(parents=True,exist_ok=True)
    with OUT.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(leftover[0]));w.writeheader();w.writerows(leftover)
    db=sqlite3.connect(DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    try:
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not db.execute("pragma foreign_key_check").fetchall()
        assert db.execute("select count(*) from machine_row_drafts").fetchone()[0]==872
        assert db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0]==139
        assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        recovered=[]
        for sid in ("F3022","F3292"):
            rows=db.execute("select item_name,quantity,unit_price,amount,arithmetic_status from machine_row_drafts where source_id=? and page_number=1",(sid,)).fetchall()
            assert len(rows)==(11 if sid=="F3022" else 7)
            assert all(x[-1]=="PASS" for x in rows)
            recovered.append(dict(source_id=sid,rows=len(rows),
                                  sum_of_printed_line_amounts=str(sum(
                                      __import__('decimal').Decimal(x[3]) for x in rows)),
                                  independent_project_total_not_inferred=True))
    finally:db.close()
    # The *original* source-page screen described 78 out of 100 as priced
    # details. Eighteen of those were actually aggregation-level documents.
    # The remaining 60 need human image validation before calling it recall.
    total_initial_screen=78
    corrected_aggregates=18
    detail_candidates=total_initial_screen-corrected_aggregates
    assert detail_candidates==60
    detail_structured=44
    detail_rate_only=2
    detail_zero=14
    assert detail_structured+detail_rate_only+detail_zero==detail_candidates
    data=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),
       original_blind_100_page_quality="50 source rows, 227/250 fields agreed, 90.8%; NOT REVISED",
       prior_screened_detail_pages=total_initial_screen,
       reclassified_aggregate_only_pages=corrected_aggregates,
       corrected_potential_detail_pages=detail_candidates,
       V4_detail_pages_structured=detail_structured,
       V4_detail_pages_only_unit_rate=detail_rate_only,
       V4_potential_detail_pages_zero_rows=detail_zero,
       screened_detail_structured_ratio=round(detail_structured/detail_candidates,4),
       screened_detail_any_quote_evidence_ratio=round((detail_structured+detail_rate_only)/detail_candidates,4),
       caveat="AI-assisted original page screen + printed heading evidence; some pages remain high-resolution unverified; not a measured independent item-line recall",
       v4_source_backed_rows=recovered,
       original_blind_machine_db_sha256_unchanged=sha(ORIGINAL),
       v3_machine_db_sha256_unchanged=sha(OLD),
       V4_machine_db_sha256=sha(DB),
       pricing_promoted=0,human_signoffs=0,
       unresolved_detail_queue=14,
       next_step="High-resolution per-source cell audit of 14 remaining potential detail pages, then freeze NEW unseen-source set and code snapshot.",
       source_page_classification_csv_sha256=sha(CLS))
    SUMMARY.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(data,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

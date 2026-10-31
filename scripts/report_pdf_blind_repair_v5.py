"""Freeze V5 per-page evidence and unresolved nine-page work queue.

Only reads archived blind page classifications, source OCR and SQLite.
Writes isolated V5 QA files, not the original blind/production databases.
"""
from __future__ import annotations
import csv,json,hashlib,sqlite3
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
B=ROOT/"data/pdf-corpus-full-completion-01"
V4=B/"blind100-repair-v4-20261016"
V5=B/"blind100-repair-v5-20261016"
ORIGINAL=B/"full-corpus-machine-01/machine-drafts.sqlite3"
FILE=V4/"qa-reports/v4-unresolved-itemized-14.csv"
DETAIL=V5/"qa-reports/v5-reviewed14-disposition.csv"
REMAINING=V5/"qa-reports/v5-residual-priced-9.csv"
SUMMARY=V5/"qa-reports/v5-seen100-corrected-coverage.json"
RESOLVED={
    ("F3315",2):"STRUCTURED_FACADE_INSPECTION",
    ("F1519",1):"EVIDENCE_ONLY_NO_ITEM_UNIT",
    ("F3154",1):"EVIDENCE_ONLY_NO_ITEM_UNIT",
    ("F3518",1):"EVIDENCE_ONLY_ANNUAL_THREE_FACTORS",
    ("F3518",2):"EVIDENCE_ONLY_CONTINUATION_PRIOR_SOURCE_HEADER"}
NEXT={
    "F2874":"Check per-metre maintenance rate versus aggregate package; no guessing quantity from totals.",
    "F2886":"Verify source area unit OCR and currency/line amount before binding carpet and installation.",
    "F3115":"Severe OCR corruption despite both rotations; independently crop cells and inspect layout before another OCR attempt.",
    "F2917":"Untaxed/taxed rate and line amount tax basis needs source-image crosscheck.",
    "F3042":"Printed composite flooring unit rates with malformed square-metre OCR; recover only rate-only evidence with proof.",
    "F2919":"Equipment price and amount visible but count not separately legible; never infer qty=1.",
    "F2945":"Multi-model vendor quotation and mixed amount headers; review independent row positions and tax basis.",
    "F1555":"Curtain area-unit OCR and wrapped product names; confirm printed row cells in original rendering.",
    "F1307":"Signage materials/labor/facility-count quote; require separate compound rate basis."}

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def run():
    for p in (DETAIL,REMAINING,SUMMARY):
        if p.exists():raise RuntimeError("Immutable V5 QA output exists, not overwriting "+str(p))
    prior=list(csv.DictReader(FILE.open(encoding="utf-8-sig",newline="")))
    assert len(prior)==14
    db=sqlite3.connect((V5/"machine-drafts-replay.sqlite3").resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    db.row_factory=sqlite3.Row
    rows=[];remaining=[];kinds=Counter()
    try:
        for item in prior:
            sid,pno=item["source_id"],int(item["page"])
            k=(sid,pno)
            count=db.execute("select count(*) from machine_row_drafts where source_id=? and page_number=?",(sid,pno)).fetchone()[0]
            status=db.execute("select status from machine_page_checkpoint where source_id=? and page_number=?",(sid,pno)).fetchone()[0]
            if k in RESOLVED:
                assert count=={("F3315",2):1,("F1519",1):5,("F3154",1):1,
                              ("F3518",1):6,("F3518",2):5}[k]
                result=RESOLVED[k]
            else:
                assert count==0
                assert sid in NEXT
                result="ZERO_ROWS_NEEDS_ORIGINAL_CELL_REVIEW"
            row=dict(item)
            row["V5_machine_row_count"]=count
            row["V5_page_status"]=status
            row["V5_source_evidence_state"]=result
            row["human_field_signoff"]="FALSE"
            row["V5_next_step"]=NEXT.get(sid,"Needs human quote-unit or multi-factor basis confirmation before promotion")
            rows.append(row);kinds[result]+=1
            if count==0:remaining.append(row)
        assert len(remaining)==9,len(remaining)
        assert db.execute("select count(*) from machine_row_drafts").fetchone()[0]==890
        assert db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0]==140
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not db.execute("pragma foreign_key_check").fetchall()
        assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
    finally:db.close()
    DETAIL.parent.mkdir(parents=True,exist_ok=True)
    for p,values in ((DETAIL,rows),(REMAINING,remaining)):
        with p.open("w",encoding="utf-8-sig",newline="") as stream:
            w=csv.DictWriter(stream,fieldnames=list(rows[0]))
            w.writeheader();w.writerows(values)
    # From the prior corrected 60 page type screen:
    # V4=44 complete,2 standalone unit rates,14 zero.
    # V5=45 complete,2 standalone unit rates,4 nonstandard evidence,
    #    and 9 zero.
    summary=dict(
        generated_utc=datetime.now(timezone.utc).isoformat(),
        status="SEEN_POST_BLIND_V5_SOURCE_EVIDENCE_SCREEN_NOT_NEW_BLIND",
        original_first_unseen_source_field_score="227/250 = 90.8% (unchanged)",
        original_blind_pages=100,corrected_screen_potential_detail_pages=60,
        V5_detail_pages_meeting_minimum_structured_gate=45,
        V5_detail_pages_only_composite_unit_rates=2,
        V5_detail_pages_with_nonstandard_partial_price_evidence=4,
        V5_potential_itemized_pages_with_zero_rows=9,
        seen_cohort_screen_structured_page_ratio=round(45/60,4),
        seen_cohort_screen_any_machine_evidence_ratio=round((45+2+4)/60,4),
        row_level_source_recall=None,
        independent_unseen_source_field_accuracy_after_repairs=None,
        actual_ai_or_engineer_human_signoff=0,
        business_price_promotion=0,
        corrected_source_screen_caveat="18 aggregate-only pages removed from prior 78-page first screen; the 60-page revised denominator is a source-title/AI-page screening estimate, not independent full-resolution item-by-item recall.",
        annual_facility_quote=dict(source_id="F3518",pages=2,
            printed_annual_aggregate=48340,extractor_partial_source_printed_amount_total=40876,
            unexplained_residual_to_source_total=7464,
            source_rows_not_all_identified=True,
            no_missing_amount_filled_by_arithmetic=True,
            standard_unit_quantity_not_assumed=True),
        remaining_work_queue=[f"{r['source_id']}-p{r['page']}" for r in remaining],
        source_quote_regression_status=dict(kinds),
        original_blind_db_sha256=sha(ORIGINAL),
        isolated_v5_db_sha256=sha(V5/"machine-drafts-replay.sqlite3"),
        preceding_v4_unresolved_source_sha256=sha(FILE),
        approval_for_500_pages=False)
    SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

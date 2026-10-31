"""Read-only V7 5-page disposition and corrected seen-screen metrics."""
from __future__ import annotations
import csv,json,hashlib,sqlite3
from pathlib import Path
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
B=ROOT/"data/pdf-corpus-full-completion-01"
V6=B/"blind100-repair-v6-20261016"
V7=B/"blind100-repair-v7-20261016"
IN=V6/"qa-reports/v6-remaining-5.csv"
QA=V7/"qa-reports"
RESULT=QA/"v7-five-page-disposition.csv"
REMAIN=QA/"v7-f3115-unresolved.csv"
SUMMARY=QA/"v7-seen100-corrected-coverage.json"
DETAILS={
 "F2886":("SOURCE_PIXEL_VERIFIED_M2_TWO_COMPLETE_LINES_REVIEW_REQUIRED",2),
 "F3042":("SOURCE_PIXEL_VERIFIED_M2_THREE_UNIT_RATES_NO_PROJECT_QTY",3),
 "F2919":("UNIT_RATE_ONLY_QTY_STAMP_OBSCURED",1),
 "F1307":("TWO_COMPONENT_COSTS_NO_INDEPENDENT_COMPOSITE_UNIT_RATE",2),
 "F3115":("ZERO_ROWS_NEEDS_LOCAL_CELL_OCR_AND_GRID_REBUILD",0)
}
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def run():
    if any(x.exists() for x in (RESULT,REMAIN,SUMMARY)):
        raise RuntimeError("V7 reports already exist. Never overwrite comparison.")
    src=list(csv.DictReader(IN.open(encoding="utf-8-sig",newline="")))
    assert len(src)==5
    db=sqlite3.connect((V7/"machine-drafts-replay.sqlite3").resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    entries=[]
    try:
        for s in src:
            sid=s["source_id"];expected_status,expected_num=DETAILS[sid]
            row=db.execute("select status,draft_count from machine_page_checkpoint where source_id=? and page_number=1",(sid,)).fetchone()
            assert row and row[1]==expected_num
            status,actual_count=row
            data=dict(s)
            data.update(V7_status=status,V7_draft_count=actual_count,
                        V7_detail_evidence_status=expected_status,
                        source_image_human_approval="FALSE",
                        official_price_release="FALSE")
            entries.append(data)
        assert db.execute("select count(*) from machine_row_drafts").fetchone()[0]==918
        assert db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0]==143
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not db.execute("pragma foreign_key_check").fetchall()
        assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
    finally:db.close()
    QA.mkdir(parents=True,exist_ok=True)
    for path,data in ((RESULT,entries),(REMAIN,[z for z in entries if z["source_id"]=="F3115"])):
        with path.open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=list(entries[0]))
            writer.writeheader();writer.writerows(data)
    s=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),
        report_type="SEEN_100_PAGE_POST_BLIND_V7_PIXEL_AUDIT_NOT_FRESH_BLIND",
        original_50_item_250_field_score="227/250 = 90.8%, UNCHANGED",
        corrected_screen_potential_detail_pages=60,
        V7_structured_page_screen=48,
        V7_unit_rate_only_page_screen=4,
        V7_nonstandard_composite_or_multifactor_partial=7,
        V7_zero_row_page_screen=1,
        V7_structured_screen_ratio=0.8,
        V7_any_evidence_screen_ratio=round(59/60,4),
        V7_additional_machine_drafts=8,
        V7_potential_price_pages_still_zero=["F3115-p1"],
        sample_source_has_no_engineer_signoff=True,
        unit_corrections_AI_pixel_observations_not_engineer_approved=True,
        F3115_prep_note="90/270-degree source raster candidates archived; local-cell PP-OCR NOT performed or accepted in this phase",
        actual_verified_price_line_recall=None,
        new_unseen_source_accuracy=None,
        approval_for_500_pages=False,
        source_ocr_never_modified=True,
        source_visual_unit_manifest_sha256=sha(QA/"source-unit-pixel-verification.json"),
        original_blind_db_sha256=sha(B/"full-corpus-machine-01/machine-drafts.sqlite3"),
        V6_db_sha256=sha(V6/"machine-drafts-replay.sqlite3"),
        V7_db_sha256=sha(V7/"machine-drafts-replay.sqlite3"),
        remaining_next_step="F3115 single-page grid cell segmentation, then unseen-source 100-page blind with frozen code and rubric. Do not substitute estimated cover ratios for recall.")
    SUMMARY.write_text(json.dumps(s,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(s,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

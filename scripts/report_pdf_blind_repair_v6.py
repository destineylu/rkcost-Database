"""Freeze post-blind V6 disposition, image discrepancies, and 5-page residual.

The source model/renderer evidence is retained without editing source OCR,
without a new blind score, without publishing any formal cost rows.
"""
from __future__ import annotations
import csv,hashlib,json,sqlite3
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data/pdf-corpus-full-completion-01"
V5=DATA/"blind100-repair-v5-20261016"
V6=DATA/"blind100-repair-v6-20261016"
Q=V6/"qa-reports"
CSV5=V5/"qa-reports/v5-residual-priced-9.csv"
ORIGINAL=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
WORK=V6/"machine-drafts-replay.sqlite3"
CSVOUT=Q/"v6-remaining-5.csv"
ALL=Q/"v6-reviewed-9-disposition.csv"
AUDIT=Q/"v6-source-image-discrepancies.csv"
SUMMARY=Q/"v6-seen100-coverage-summary.json"
REPLACED={
    ("F2945",1):("STRUCTURED_EXPLICIT_PRINTED_1_TAI",3),
    ("F1555",1):("STRUCTURED_TEN_SOURCE_ROWS_THREE_SQUAREMETRE_OCR_REJECTED",10),
    ("F2917",1):("PARTIAL_TAX_COLUMN_HEADING_AMBIGUOUS_UNIT_MISSING",4),
    ("F2874",1):("PARTIAL_ORIGINAL_IMAGE_SQUAREMETRE_OCR_LOST_EXPONENT",3)
}
DIFFERENCES=[
    dict(source_id="F2874",page=1,source_printed_unit_header="单价（元/m²） / 面积（m²）",
         source_OCR_interpretation="单价(元/m) / 面积(m)",
         source_evidence_image=str(Q/"original-page-evidence/F2874-p1.jpg"),
         source_visual_inspection="AI_ASSISTED_ORIGINAL_PIXEL_INSPECTION",
         consequence="OCR dropped squared exponent; V6 machine unit remains NULL until explicit source-image field correction, not priced per metre.",
         machine_ocr_edited=False,human_approved=False),
    dict(source_id="F1555",page=1,source_printed_unit_header="m² in curtain-area item cells",
         source_OCR_interpretation="Broken unit fragments $m^{}$ and $m^$",
         source_evidence_image=str(Q/"original-page-evidence/F1555-p1.jpg"),
         source_visual_inspection="AI_ASSISTED_ORIGINAL_PIXEL_INSPECTION",
         consequence="Three square-metre lines excluded from the 10 clean-unit machine drafts; no OCR unit normalization applied.",
         machine_ocr_edited=False,human_approved=False),
    dict(source_id="F2917",page=1,source_printed_unit_header="原图金额列标题为税费金额",
         source_OCR_interpretation="税费金额",
         source_evidence_image=str(Q/"original-page-evidence/F2917-p1.jpg"),
         source_visual_inspection="AI_ASSISTED_ORIGINAL_PIXEL_INSPECTION",
         consequence="Values reconcile as taxed line totals; source column title remains semantically ambiguous and item units are absent; business price NOT approved.",
         machine_ocr_edited=False,human_approved=False),
    dict(source_id="F2945",page=1,source_printed_unit_header="数量、单价、金额；数量单元格显示1台",
         source_OCR_interpretation="数量、单价、1120金额；三行1台",
         source_evidence_image=str(Q/"original-page-evidence/F2945-p1.jpg"),
         source_visual_inspection="AI_ASSISTED_ORIGINAL_PIXEL_INSPECTION",
         consequence="Original heading says 金额 without numerical prefix; three source-printed vendor rows independently sum to quoted total 14360. Human approval still pending.",
         machine_ocr_edited=False,human_approved=False)
]

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def run():
    if any(p.exists() for p in (CSVOUT,ALL,AUDIT,SUMMARY)):
        raise RuntimeError("Frozen V6 QA outputs already exist; refuse overwriting")
    rows=list(csv.DictReader(CSV5.open(encoding="utf-8-sig",newline="")))
    assert len(rows)==9
    db=sqlite3.connect(WORK.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    db.row_factory=sqlite3.Row
    finished=[];remaining=[]
    try:
        for x in rows:
            sid,pno=x["source_id"],int(x["page"])
            k=(sid,pno)
            cnt=db.execute("select count(*) from machine_row_drafts where source_id=? and page_number=?",
                           k).fetchone()[0]
            status=db.execute("select status from machine_page_checkpoint where source_id=? and page_number=?",
                              k).fetchone()[0]
            if k in REPLACED:
                result,expected=REPLACED[k]
                assert cnt==expected,(sid,cnt,expected)
            else:
                result="ZERO_SOURCE_ROWS_NEEDS_CELL_REVIEW"
                assert cnt==0
            entry=dict(x)
            entry.update(V6_machine_rows=cnt,V6_page_status=status,
               V6_disposition=result,source_pixel_review_not_human_signoff="TRUE",
               safe_for_formal_price_release="FALSE")
            finished.append(entry)
            if cnt==0:remaining.append(entry)
        assert len(remaining)==5
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert db.execute("pragma foreign_key_check").fetchall()==[]
        assert db.execute("select count(*) from machine_row_drafts").fetchone()[0]==910
        assert db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0]==142
        assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
    finally:db.close()
    Q.mkdir(parents=True,exist_ok=True)
    for file,entries in ((CSVOUT,remaining),(ALL,finished),(AUDIT,DIFFERENCES)):
        with file.open("w",encoding="utf-8-sig",newline="") as out:
            writer=csv.DictWriter(out,fieldnames=list(entries[0]))
            writer.writeheader();writer.writerows(entries)
    summary=dict(
        time_utc=datetime.now(timezone.utc).isoformat(),
        cohort_type="SEEN_POST_BLIND_100_PAGE_REPAIR_NOT_FRESH_BLIND",
        first_blind_quality_still="227/250=90.8%",
        corrected_potential_priced_detail_pages=60,
        V6_structured_priced_detail_pages=47,
        V6_unit_rate_only_pages=2,
        V6_nonstandard_partial_priced_pages=6,
        V6_zero_row_potential_price_pages=5,
        ratio_structured_page_screen=round(47/60,4),
        ratio_any_machine_price_evidence_page_screen=round(55/60,4),
        actual_source_line_recall=None,
        post_repair_unseen_source_field_accuracy=None,
        site_image_square_metre_ocr_discrepancies=2,
        source_image_discrepancy_csv_sha256=sha(AUDIT),
        original_blind_sqlite_sha256=sha(ORIGINAL),
        isolated_V6_sqlite_sha256=sha(WORK),
        human_source_price_signoffs=0,approved_business_rows=0,
        V6_recovered_rows=20,V6_new_structured_pages=2,
        V6_residual_work=[f"{x['source_id']}-p{x['page']}" for x in remaining],
        remaining_page_count=5,
        limitation="Source screen excludes 18 summary/aggregate-only pages from the older 78-page initial figure; 60-page corrected denominator and candidate item types still need independently signed line-by-line original-PDF enumeration.",
        no_500_page_approval=True)
    SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

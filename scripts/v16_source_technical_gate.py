"""V16 exhaustive technical QA gate & source-level machine dossier status.

IMPORTANT: Machine screening is NOT the authoritative truth of printed
source price rows and never marks HumanConfirmed or PricePublication.
Safe to rerun hourly; source-specific unresolved cases remain visible.
"""
from __future__ import annotations
import sqlite3,csv,json,sys
from pathlib import Path
from collections import Counter
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.v16_corpus_acceptance import DATABASE,OUT,utc,sql
REPORT=OUT/"V16-TECHNICAL-MACHINE-QUALITY-GATE.json"
def main():
    with closing(sqlite3.connect(DATABASE)) as db:
        sql(db)
        fields={r[1] for r in db.execute("pragma table_info(sources)")}
        if "machine_technical_status" not in fields:
            db.execute("""ALTER TABLE sources ADD COLUMN machine_technical_status
                    TEXT NOT NULL DEFAULT 'IN_PROGRESS'""")
        if "source_business_and_price_approved" not in fields:
            db.execute("""ALTER TABLE sources ADD COLUMN source_business_and_price_approved
                INTEGER NOT NULL DEFAULT 0""")
        if "source_machine_issue_pages" not in fields:
            db.execute("""ALTER TABLE sources ADD COLUMN source_machine_issue_pages
               INTEGER NOT NULL DEFAULT 0""")
        complete=("DONE_V16","DONE_REUSED_V14")
        machine_page=Counter()
        for (sha,n,pcount) in db.execute("SELECT sha,page_count,machine_pages FROM sources"):
            if n==0:
                category="BLOCKED_ORIGINAL_PDF_UNREADABLE_ZERO_PAGES"
                issue_pages=0
                db.execute("""UPDATE sources SET machine_technical_status=?,
                     source_machine_issue_pages=? WHERE sha=?""",(category,issue_pages,sha))
                machine_page[category]+=1
                continue
            totals=db.execute("""SELECT count(*),
                  sum(independent_det_status in ('DONE_V16','DONE_REUSED_V14')),
                  sum(independent_rec_status in ('DONE_V16','DONE_REUSED_V14')),
                  sum(machine_issue_reason!=''),
                  sum(independent_det_status='BLOCKED_RETRY_EXHAUSTED' OR
                      independent_rec_status='BLOCKED_TEXT_RECHECK')
                  FROM pages WHERE source_sha=?""",(sha,)).fetchone()
            expected,det,rec,risk,blocking=totals
            if expected!=n:category="BLOCKED_PAGE_COUNT_NOT_MATCHING_PDF"
            elif blocking:category="BLOCKED_SOURCE_IMAGE_OR_OCR_TECHNICAL_ERROR"
            elif det<n or rec<n:category="IN_PROGRESS_INDEPENDENT_SOURCE_IMAGE_CHECK"
            elif risk:category="MACHINE_DOUBLE_OCR_SCREENED_HAS_SOURCE_RISK_OR_UNPROVEN_LINES"
            else:category="MACHINE_DOUBLE_OCR_SCREENED_NO_KNOWN_FLAGS_SOURCE_TRUTH_PENDING"
            db.execute("""UPDATE sources SET machine_technical_status=?,
                 source_machine_issue_pages=? WHERE sha=?""",(category,risk,sha))
            machine_page[category]+=1
        db.commit()
        if sum(machine_page.values())!=1349:raise ValueError("Source classification did not cover all 1,349 PDF files")
        report=dict(utc=utc(),all_pdf_files_classified=1349,
            source_document_machine_gate_counts=dict(machine_page),
            sources_marked_formally_approved=db.execute("SELECT sum(source_business_and_price_approved) FROM sources").fetchone()[0],
            pages_machine_price_source_truth_confirmed=db.execute(
               "SELECT count(*) FROM pages WHERE source_truth_status='SOURCE_TRUTH_VERIFIED'").fetchone()[0],
            machine_screened_source_does_not_imply_formal_price_suitability=True,
            contract_scope_tax_versions_and_line_recall_not_fully_established=True)
        REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

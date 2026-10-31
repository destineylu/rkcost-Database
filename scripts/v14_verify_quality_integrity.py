"""V14 immutable source baseline and QA artifacts integrity check.

No edits to production corpus or any price records. Correctly separates:
(1) first saved OCR geometry,
(2) independent PP-OCRv6 reading the saved field crops,
(3) independent PP-OCRv6 text box detection (still in progress),
(4) human/engineer source price truth not yet audited.
"""
from __future__ import annotations
import csv,sqlite3,json,hashlib
from collections import Counter
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
GEO=QA/"v14-zero-draft-1501-geometry/v14-geometry-checkpoint.sqlite3"
DET=QA/"v14-independent-page-layout-1501/v14-independent-detector-1501.sqlite3"
SECOND=QA/"v14-zero-draft-1501-geometry/v14-1063-v6-cell-independent-readback.jsonl"
V9=ROOT/"runtime/registry/v9-human-review/queue.sqlite3"
REG=ROOT/"runtime/registry/registry.sqlite3"
PDF_SHA_LIST=BASE/"bulk-parser-hashes.json"
def read_lines(path):
    return [json.loads(t) for t in path.read_text("utf8").splitlines() if t.strip()]
def main():
    with closing(sqlite3.connect("file:"+GEO.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        count=db.execute("SELECT COUNT(*) FROM page_checks").fetchone()[0]
        rows=db.execute("SELECT COALESCE(SUM(candidate_count),0), SUM(candidate_count>0) FROM page_checks").fetchone()
        assert (count,rows[0],rows[1])==(1501,1484,381)
        assert db.execute("pragma quick_check").fetchone()[0]=="ok"
    with closing(sqlite3.connect("file:"+DET.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        total=db.execute("SELECT count(*) FROM independent_page_detection WHERE status='DETECTION_DONE'").fetchone()[0]
        error=db.execute("SELECT count(*) FROM independent_page_detection WHERE status!='DETECTION_DONE'").fetchone()[0]
        mismatch=db.execute("SELECT coalesce(sum(new_region_count),0) FROM independent_page_detection").fetchone()[0]
        assert error==0 and 55<=total<=1501
        assert db.execute("pragma quick_check").fetchone()[0]=="ok"
    output=read_lines(SECOND)
    assert len(output)==1063
    assert len({r["v14_row_evidence_key"] for r in output})==1063
    agree=sum(bool(r["all_three_independent_numeric_cells_consistent"]) for r in output)
    assert agree==1046
    firststatus=json.loads((QA/"v14-other-485-automated-safety-summary.json").read_text("utf8"))
    assert firststatus["other_P0_P1_pages_processed"]==485
    assert firststatus["machine_draft_rows_covered"]==3978
    with closing(sqlite3.connect("file:"+(BASE/"machine-drafts.sqlite3").resolve().as_posix()+"?mode=ro",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert db.execute("SELECT count(*) FROM machine_page_checkpoint").fetchone()[0]==14265
        assert db.execute("SELECT count(*) FROM machine_row_drafts").fetchone()[0]==9976
        assert db.execute("SELECT count(*) FROM machine_page_checkpoint WHERE status='ERROR'").fetchone()[0]==13
    with closing(sqlite3.connect("file:"+V9.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert db.execute("SELECT count(*) FROM items").fetchone()[0]==1454
        assert db.execute("SELECT count(*) FROM events").fetchone()[0]==0
        assert db.execute("SELECT count(*) FROM items WHERE state!='PENDING'").fetchone()[0]==0
    with closing(sqlite3.connect("file:"+REG.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert db.execute("SELECT count(*) FROM core_pricepublication").fetchone()[0]==0
    parser_manifest={}
    if PDF_SHA_LIST.is_file():
        parser_manifest=json.loads(PDF_SHA_LIST.read_text("utf8")).get("source_code_sha256",{})
        if len(parser_manifest)!=8:raise ValueError("Frozen eight-parser manifest not valid")
        for rel,h in parser_manifest.items():
            digest=hashlib.sha256((ROOT/rel).read_bytes()).hexdigest()
            if digest!=h:raise ValueError("Frozen original parser changed: "+rel)
    else:raise ValueError("Frozen original parser fingerprint manifest not found")
    report=dict(verified_utc=datetime.now(timezone.utc).isoformat(),
        frozen_PDF_source_files=1349,frozen_PDF_source_pages=14265,
        original_machine_draft_rows=9976,original_machine_error_checkpoints=13,
        V14_first_OCR_zero_draft_pages_completed=1501,
        V14_reconcilable_first_OCR_price_triples=1484,
        V14_primary_OCR_numeric_triplets_not_in_current_V9=1063,
        PP_OCRv6_second_number_cells_completed=1063,
        PP_OCRv6_three_numeric_fields_agreed=1046,
        second_numeric_engine_conflicts_or_low_confidence=17,
        independent_page_detector_completed_at_check=total,
        independent_new_detection_regions_at_check=mismatch,
        independent_detector_error_pages=error,
        other_machine_high_risk_pages_first_phase_completed=485,
        other_machine_high_risk_draft_rows_first_phase_checked=3978,
        original_frozen_8_parser_SHA_all_equal=True,
        V9_pending_machine_proposals=1454,V9_human_review_events=0,
        formal_price_publications=0,
        true_PDF_source_line_recall_rate_not_known=True,
        actual_price_field_accuracy_not_certified=True,
        independent_det_progress_not_equivalent_to_PDF_source_price_line_count=True)
    (QA/"V14-PRODUCTION-READONLY-QA-INTEGRITY-AUDIT.json").write_text(
        json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

"""V14 local dependent read-only merge stage.

Wait for all 1501 v6 detection pages and all 2704 original-image-only
v6 recognitions; then execute strict mixed-table extra candidate extraction.
Never edits source, V9 or price Registry. This is not an approval engine.
"""
from __future__ import annotations
from pathlib import Path
from datetime import datetime,timezone
from contextlib import closing
import json,subprocess,sys,time,sqlite3,psutil
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019/v14-independent-page-layout-1501"
DB=OUT/"v14-independent-detector-1501.sqlite3"
JOURNAL=OUT/"v14-new-independent-detected-region-v6-text.jsonl"
MARKER=OUT/"v14-auto-recognition-supervisor-launched.json"
STATUS=OUT/"v14-mixed-row-binding-status.json"
def state(**args):
    data=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),**args)
    tmp=STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(STATUS)
def count_lines():
    return sum(1 for _ in JOURNAL.open("r",encoding="utf8")) if JOURNAL.is_file() else 0
def main():
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        done,expected=db.execute("SELECT count(*),COALESCE(SUM(new_region_count),0) FROM independent_page_detection WHERE status='DETECTION_DONE'").fetchone()
        errors=db.execute("SELECT count(*) FROM independent_page_detection WHERE status!='DETECTION_DONE'").fetchone()[0]
    if done!=1501 or errors:raise RuntimeError("Independent page detector not complete and clean")
    rec_pid=int(json.loads(MARKER.read_text("utf8"))["pid"])
    for n in range(721): # 3h max
        completed=count_lines()
        if completed==expected:break
        if completed>expected:raise ValueError("Extra or duplicate v6 source recognized rows")
        if not psutil.pid_exists(rec_pid):
            state(status="RECOGNIZER_STOPPED_PREMATURELY",checked_text_regions=completed,expected=expected)
            raise RuntimeError("Recognized text region process stopped before all boxes were read")
        if n%5==0:state(status="WAITING_SECOND_OCR",checked_text_regions=completed,expected=expected)
        time.sleep(15)
    else:
        state(status="WAIT_EXCEEDED",checked_text_regions=completed,expected=expected)
        raise RuntimeError("V14 independent new text verification still incomplete after 3h")
    state(status="MERGING_INDEPENDENT_NEW_BOXES_INTO_LINE_CANDIDATES",checked_text_regions=expected)
    cmd=[sys.executable,str(ROOT/"scripts/v14_bind_new_v6_boxes_to_price_rows.py")]
    p=subprocess.run(cmd,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=sys.stdout,stderr=subprocess.STDOUT)
    if p.returncode:
        state(status="MIXED_PRICE_ROW_EXTRACTION_FAILED",returncode=p.returncode)
        raise RuntimeError("V14 mixed OCR new row detector exited with error")
    state(status="MIXED_SOURCE_ROW_HYPOTHESES_CREATED",fully_checked_v6_regions=expected,
          machine_pdf_V9_and_registry_unmodified=True,
          all_printed_source_pages_not_human_accepted=True)
    print("V14_NEW_V6_REGION_MERGE_COMPLETE",flush=True)
if __name__=="__main__":main()

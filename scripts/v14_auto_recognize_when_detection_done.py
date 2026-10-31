"""V14 local continuation of OCRv6 text readback of novel detector boxes.

Waits until independent v6 DET pass has successfully completed 1,501 pages,
then runs v6 rec for every newly detected region absent in first OCR.
No special network, no price DB writes; restart-safe JSONL in child script.
"""
from __future__ import annotations
from pathlib import Path
from datetime import datetime,timezone
from contextlib import closing
import json,os,sqlite3,subprocess,sys,time,psutil

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019/v14-independent-page-layout-1501"
DATABASE=OUT/"v14-independent-detector-1501.sqlite3"
DET_MARKER=OUT/"v14-full-detector-active.json"
STATUS=OUT/"v14-auto-recognition-supervisor-state.json"
def save(**kw):
    d=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),**kw)
    tmp=STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(STATUS)
def detector_progress():
    with closing(sqlite3.connect("file:"+DATABASE.resolve().as_posix()+"?mode=ro",uri=True)) as c:
        finished=c.execute("SELECT count(*) FROM independent_page_detection WHERE status='DETECTION_DONE'").fetchone()[0]
        failures=c.execute("SELECT count(*) FROM independent_page_detection WHERE status!='DETECTION_DONE'").fetchone()[0]
    return finished,failures
def run():
    data=json.loads(DET_MARKER.read_text("utf8"))
    pid=int(data["pid"])
    for round in range(721): # 3h maximum, no infinite loop
        finished,errors=detector_progress()
        if errors:
            save(status="DETECTOR_ERRORS_REQUIRE_REVIEW",pages_finished=finished,error_pages=errors)
            raise ValueError("Independent text detector has page errors, do not treat them as no text")
        if finished==1501:break
        if not psutil.pid_exists(pid):
            save(status="DETECTOR_STOPPED_BEFORE_ALL_PAGES",pages_finished=finished,error_pages=errors)
            raise RuntimeError("Detector stopped early, restart detector before reading all new regions")
        if round%4==0:
            save(status="WAITING_FOR_DETECTOR_TO_FINISH",pages_finished=finished,error_pages=errors)
        time.sleep(15)
    else:
        save(status="DETECTOR_WAIT_TIME_EXCEEDED",pages_finished=finished,error_pages=errors)
        raise RuntimeError("Detector unfinished after 3h")
    save(status="RECOGNITION_STARTED",pages_finished=1501,error_pages=0)
    env=dict(os.environ,PYTHONPATH=str(ROOT/"runtime/v13-paddlex-3.7.2"),PYTHONUNBUFFERED="1")
    command=[sys.executable,"-u",str(ROOT/"scripts/v14_readback_new_det_regions.py"),
             "--max-new-regions","100000"]
    result=subprocess.run(command,cwd=ROOT,env=env,stdin=subprocess.DEVNULL,
        stdout=sys.stdout,stderr=subprocess.STDOUT,check=False)
    if result.returncode:
        save(status="RECOGNIZER_FAILED_RESTARTABLE",return_code=result.returncode)
        raise RuntimeError("V14 independent detected text rec returned failure")
    save(status="DETECTOR_AND_SECOND_REC_RECHECK_EXECUTED",
         pages_finished=1501,rec_complete=True,
         formal_price_approvals=0,
         exact_source_PDF_page_price_row_recall_not_certified=True)
    print("V14_ALL_NOVEL_DETECTION_REGIONS_RECOGNIZED",flush=True)
if __name__=="__main__":run()

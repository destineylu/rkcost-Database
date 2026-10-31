r"""Read-only status for the 14,265-page local machine-only extraction.

PowerShell:
  Set-Location 'D:\程序\database'
  python scripts\check_pdf_full_bulk_status.py
"""
from __future__ import annotations
import json,sqlite3,subprocess,sys,shutil
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import DATA
from run_pdf_full_bulk_resumable import LOCK, controller_pid_state, bulk_ocr_child_active, SNAPSHOTS, CRASH_HISTORY

BASE=DATA/"machine-all-14265-bulk-20261017"
STATE=BASE/"full-corpus-progress.json"
DB=BASE/"machine-drafts.sqlite3"
LAUNCH=BASE/"bulk-controller-launch.json"
STOP=BASE/"STOP_BULK_AFTER_CURRENT_BATCH"
TOTAL=14265

def run():
    state=json.loads(STATE.read_text("utf8")) if STATE.exists() else {}
    launch=json.loads(LAUNCH.read_text("utf8")) if LAUNCH.exists() else {}
    launch_pid=launch.get("pid")
    pids=set()
    if launch_pid:
        pids.add(int(launch_pid))
    lock_pid=None
    if LOCK.exists():
        try:
            lock_pid=int(LOCK.read_text(encoding="utf8").split()[0])
            pids.add(lock_pid)
        except (ValueError,IndexError,OSError):pids.add(-1)
    checks={n:controller_pid_state(n) for n in pids}
    running=(True if True in checks.values() else None if None in checks.values() else False)
    pid=(lock_pid if lock_pid and checks.get(lock_pid) is True
         else next((n for n,v in checks.items() if v is True),launch_pid))
    db=sqlite3.connect(DB.resolve().as_uri()+"?mode=ro",uri=True,timeout=30)
    try:
        statuses=dict(db.execute("select status,count(*) from machine_page_checkpoint group by status"))
        rows=db.execute("select count(*) from machine_row_drafts").fetchone()[0]
        done=sum(statuses.get(x,0) for x in ("STRUCTURED","REVIEW_REQUIRED","NO_TEXT"))
        approved=db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]
        integrity=db.execute("pragma quick_check").fetchone()[0]
    finally:db.close()
    child_running=bulk_ocr_child_active()
    safely_stopped=(running is False and child_running is False and integrity=="ok")
    recent_backups=sorted(SNAPSHOTS.glob("machine-*.sqlite3")) if SNAPSHOTS.exists() else []
    fatal_crashes=0
    if CRASH_HISTORY.exists():
        try:fatal_crashes=len(json.loads(CRASH_HISTORY.read_text(encoding="utf8")))
        except (ValueError,OSError):fatal_crashes=None
    print(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),
         total_pages=TOTAL,completed_machine_pages=done,remaining_machine_pages=TOTAL-done,
         percentage=round(100*done/TOTAL,2),
         machine_draft_rows=rows,structured_pages=statuses.get("STRUCTURED",0),
         review_required_pages=statuses.get("REVIEW_REQUIRED",0),
         error_pages=statuses.get("ERROR",0),
         db_integrity=integrity,official_approved_rows=approved,
         controller_pid=pid,controller_active=running,ocr_child_active=child_running,
         registered_launch_pid=launch_pid,
         controller_state=state.get("status"),
         ocr_backend=state.get("ocr_backend","CPU_OR_UNKNOWN"),
         gpu_disabled_after_error=(BASE/"gpu-production-disabled.marker").exists(),
         batch=state.get("current_batch",state.get("completed_batches",
                      state.get("last_batch_started",state.get("total_batches_started")))),
         expected_remaining_hours_at_observed_rate=state.get("ETA_hours_at_observed_rate"),
         free_disk_GiB=round(shutil.disk_usage("D:/").free/1024**3,2),
         stop_requested=STOP.exists(),safe_to_shutdown_now=safely_stopped,
         recovery_snapshots=len(recent_backups),
         crash_events=fatal_crashes,
         output_database=str(DB),batch_log_directory=str(BASE/"logs")),
         ensure_ascii=False,indent=2))
if __name__=="__main__":run()

"""One-time, bounded, safe handoff from old OCR process to fast-first runner.

Local Windows utility for a controller upgrade ONLY. Has no effect on the
underlying frozen parser, machine SQLite content, prices or task scheduler.
"""
from __future__ import annotations
import json
import os
import sys
import time
from datetime import datetime,timezone
from pathlib import Path

import control_pdf_full_bulk as ctrl
from run_pdf_full_bulk_resumable import BASE,LOCK

LOG=BASE/"fastfirst-handoff.log"
DONE=BASE/"fastfirst-handoff-result.json"
EXPECTED_FAST="run_pdf_corpus_fastfirst.py"
MAX_WAIT_SECONDS=1200

def write(message):
    with LOG.open("a",encoding="utf8") as f:
        f.write(datetime.now(timezone.utc).isoformat()+" "+message+"\n")

def main():
    write("START handoff waiting for graceful 20-page boundary")
    deadline=time.monotonic()+MAX_WAIT_SECONDS
    observed_old=False
    while time.monotonic()<deadline:
        status=ctrl.active_controller()
        if status is None:
            write("STOP old process identity unknown; manual review required")
            return 3
        if status is True:
            observed_old=True
            time.sleep(15)
            continue
        # Old controller has actually exited and no child process remains.
        # Respect 'safe-to-shutdown' status check, parser hashes, and DB checks.
        try:
            import run_pdf_full_bulk_resumable as runner
            import sqlite3
            with sqlite3.connect(f"file:{runner.DB.resolve().as_posix()}?mode=ro",
                                 uri=True,timeout=30) as db:
                if db.execute("pragma integrity_check").fetchone()[0]!="ok":
                    write("STOP DB integrity fail")
                    return 4
            runner.load_frozen_parser_hashes()
            if EXPECTED_FAST not in str(runner.RUN):
                write("STOP runner not configured for fast-first")
                return 5
            write("OLD STOPPED verified DB and frozen code hashes; START NEW")
            ctrl.start()
            time.sleep(6)
            active=ctrl.active_controller()
            info=dict(time_utc=datetime.now(timezone.utc).isoformat(),
                      old_seen=observed_old, new_launch_attempted=True,
                      fast_runner=str(runner.RUN),active_after_launch=active)
            DONE.write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf8")
            write("HANDOFF result="+json.dumps(info,ensure_ascii=False))
            return 0 if active is True else 6
        except Exception as exc:
            write("ERROR "+type(exc).__name__+":"+str(exc)[:260])
            return 7
    write("TIMEOUT current batch still running; hourly auto-resume remains configured")
    return 2

if __name__=="__main__":
    sys.exit(main())

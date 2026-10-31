"""Manage the full-corpus OCR controller over repeated two-day power-on windows.

PowerShell:
  python scripts\\control_pdf_full_bulk.py status
  python scripts\\control_pdf_full_bulk.py stop
  python scripts\\control_pdf_full_bulk.py start

'stop' waits for current 20-page batch; normal Windows shutdown can
interrupt a page and rely on SQLite rollback plus next-logon resume. 'ensure'
is idempotent for a Windows Task Scheduler logon trigger.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone

from run_pdf_full_bulk_resumable import (
    BASE, DB, LOCK, LOGS, PARSER_HASHES, ROOT, STOP, STATE,
    controller_pid_state, bulk_ocr_child_active, load_frozen_parser_hashes,
    MUTEX,
)

LAUNCH = BASE / "bulk-controller-launch.json"
RUNNER = ROOT / "scripts/run_pdf_full_bulk_resumable.py"
STATUS_SCRIPT = ROOT / "scripts/check_pdf_full_bulk_status.py"
CONTROLLER_LOG = BASE / "bulk-controller.log"
AUTOSTART_LOG = BASE / "logon-auto-resume.log"
def existing_owner_mutex():
    """True while a process owns the SQLite-writer guard; None if unreadable."""
    if sys.platform != "win32":
        return None
    import msvcrt
    if not MUTEX.exists():
        return False
    try:
        with MUTEX.open("r+b") as handle:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            return False
    except OSError:
        return None


HALT_STATES = {
    "ALL_UNIQUE_PAGES_MACHINE_ATTEMPTS_COMPLETE",
    "MACHINE_ATTEMPTS_COMPLETE_WITH_ERROR_PAGES",
    "TOO_MANY_OCR_ACCESS_VIOLATIONS_REVIEW_REQUIRED",
    "NO_SUCCESSFUL_NEW_PAGES_IN_TWO_BATCHES",
    "PARSER_SOURCE_CHANGED_REFUSE_TO_CONTINUE",
    "DRAWING_SCREEN_CODE_CHANGED_REFUSE_TO_CONTINUE",
    "FAST_FIRST_PARSER_CHANGED_REFUSE_TO_CONTINUE",
    "GPU_PARSER_CHANGED_REFUSE_TO_CONTINUE",
    "LOW_DISK_SPACE_STOP",
    "DB_INTEGRITY_OR_UNEXPECTED_APPROVED_ROW_STOP",
    "ORCHESTRATOR_EXCEPTION",
}


def ensure():
    """Idempotent logon start; do not auto-resume severe terminal failures."""
    state = active_controller()
    if state is True:
        print("Already running: no duplicate controller launched.")
        return
    if state is None:
        raise RuntimeError("Cannot identify controller/child; refuse automatic startup")
    previous = json.loads(STATE.read_text(encoding="utf8")) if STATE.exists() else {}
    current_status = previous.get("status", "")
    if current_status in HALT_STATES or (current_status.startswith("BATCH_") and (
            "_DB_VALIDATION_FAILED" in current_status or "_RETURN_" in current_status)):
        print("Automatic restart intentionally held:", current_status)
        return
    start()


def active_controller():
    """Fail closed when a possible writer owns the OS mutex."""
    mutex_state = existing_owner_mutex()
    if mutex_state is True:
        return True
    if mutex_state is None:
        return None
    pids = []
    if LOCK.exists():
        try:
            pids.append(int(LOCK.read_text(encoding="utf8").split()[0]))
        except (IndexError, ValueError, OSError):
            return None
    if LAUNCH.exists():
        try:
            pid = json.loads(LAUNCH.read_text(encoding="utf8")).get("pid")
            if pid is not None:
                pids.append(int(pid))
        except (OSError, ValueError, TypeError):
            return None
    child_active = bulk_ocr_child_active()
    if child_active is True:
        return True
    if child_active is None:
        return None
    if not pids:
        return False
    results = [controller_pid_state(p) for p in set(pids)]
    if True in results:
        return True
    if None in results:
        return None
    return False


def start():
    if sys.platform != "win32":
        raise RuntimeError("Use Windows PowerShell on D: for this command")
    state = active_controller()
    if state is True:
        raise RuntimeError("Controller is already running; do not launch another")
    if state is None:
        raise RuntimeError("Cannot verify old controller exited; refusing restart")
    if not DB.is_file() or not PARSER_HASHES.is_file():
        raise RuntimeError("Machine DB / frozen parser fingerprint is missing")
    load_frozen_parser_hashes()
    LOGS.mkdir(parents=True, exist_ok=True)
    if STOP.exists():
        STOP.unlink()  # Only after confirming previous controller is stopped.

    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    with CONTROLLER_LOG.open("ab") as log:
        proc = subprocess.Popen([sys.executable, "-u", str(RUNNER)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, creationflags=flags,
            close_fds=True)
    launch = {
        "launch_utc": datetime.now(timezone.utc).isoformat(),
        "pid": proc.pid,
        "command": [sys.executable, "-u", str(RUNNER)],
        "log": str(CONTROLLER_LOG),
        "outdir": str(BASE),
        "background_task_is_local_OS_process": True,
        "requires_machine_power_and_no_sleep": True,
        "finish_time_not_guaranteed": True
    }
    temp = LAUNCH.with_suffix(".json.tmp")
    temp.write_text(json.dumps(launch, ensure_ascii=False, indent=2),
                    encoding="utf8")
    temp.replace(LAUNCH)
    print(json.dumps({"start_submitted": True, "pid": proc.pid,
                      "note": "Verify controller_active and progress via status; not yet a success guarantee"},
                     ensure_ascii=False, indent=2))


def stop():
    state = active_controller()
    if state is None:
        raise RuntimeError("Controller status unknown; cannot promise safe shutdown")
    if state is False:
        print("Controller not running. Existing SQLite page checkpoints are preserved.")
        return
    STOP.write_text(
        "Graceful stop: exit after current 20-page batch.\n", encoding="utf8")
    print("Stop requested. Current batch continues until completion.")
    print("Before shutting down, run: python scripts\\control_pdf_full_bulk.py status")
    print("Require controller_active=false, controller_state=STOP_REQUESTED_AFTER_PREVIOUS_BATCH, db_integrity=ok.")


def status():
    proc = subprocess.run([sys.executable, str(STATUS_SCRIPT)],
                          cwd=ROOT, check=True)
    return proc.returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=("start", "stop", "status", "ensure"))
    args = ap.parse_args()
    if args.action == "start":
        start()
    elif args.action == "ensure":
        try:
            ensure()
        except Exception as exc:
            with AUTOSTART_LOG.open("a", encoding="utf8") as sink:
                sink.write(f"{datetime.now(timezone.utc).isoformat()} ERROR {type(exc).__name__}: {exc}\n")
            raise
        else:
            with AUTOSTART_LOG.open("a", encoding="utf8") as sink:
                sink.write(f"{datetime.now(timezone.utc).isoformat()} ensure done\n")
    elif args.action == "stop":
        stop()
    else:
        status()


if __name__ == "__main__":
    main()

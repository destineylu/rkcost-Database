"""Resume the isolated 14,265-page machine-only corpus over multiple power-on windows.

Run from the original Windows Python interpreter. Existing running controllers
remain unchanged until stopped; restarting uses this version. One SQLite writer.
Frozen parser SHA checks and page-level commits are retained. No price approval.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from run_pdf_corpus_full import ROOT, DATA, sha256
from pdf_bulk_recovery_guard import (
    ACCESS_VIOLATION, safe_sqlite_snapshot, first_unattempted_page,
    append_crash_event, read_crash_history, quarantine_repeated_crash,
)
from pdf_drawing_preocr_apply import screen_and_apply

BASE = DATA / "machine-all-14265-bulk-20261017"
DB = BASE / "machine-drafts.sqlite3"
LOGS = BASE / "logs"
STATE = BASE / "full-corpus-progress.json"
STOP = BASE / "STOP_BULK_AFTER_CURRENT_BATCH"
LOCK = BASE / "bulk-runner.pid"
MUTEX = BASE / "bulk-runner-owner.mutex"
PROV = BASE / "seed-provenance.json"
PARSER_HASHES = BASE / "bulk-parser-hashes.json"
# Isolated, auditable OCR first-pass variant. The original eight baseline
# parser files remain frozen and unchanged.
RUN = ROOT / "scripts/run_pdf_corpus_fastfirst.py"
GPU_RUN = ROOT / "scripts/run_pdf_corpus_gpufirst.py"
GPU_RUNTIME = ROOT / "scripts/pdf_cuda_runtime.py"
GPU_PYTHON = DATA / "gpu-trial-rtx50-venv" / "Scripts" / "python.exe"
# CPU fallback MUST use the original system Python even if an older
# handoff utility launched the controller from the isolated GPU venv.
CPU_PYTHON = Path(sys.base_prefix) / "python.exe"
GPU_ENABLE = BASE / "gpu-production-enabled.json"
GPU_DISABLED = BASE / "gpu-production-disabled.marker"
CHUNK = 20  # A shorter stop boundary; parser still commits every page.
SNAPSHOTS = BASE / "verified-db-snapshots"
CRASH_HISTORY = BASE / "crash-recovery-events.json"
MAX_FATAL_CRASHES_PER_RUN = 5
MIN_FREE_BYTES = 20 * 1024 ** 3
TOTAL = 14265
INITIAL_PAGES = 512
INITIAL_ROWS = 1001


def utc():
    return datetime.now(timezone.utc).isoformat()


def state_write(data):
    temp = STATE.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    os.replace(temp, STATE)


def inspect():
    conn = sqlite3.connect(DB, timeout=15)
    try:
        statuses = dict(conn.execute(
            "select status,count(*) from machine_page_checkpoint group by status"))
        rows = conn.execute("select count(*) from machine_row_drafts").fetchone()[0]
        approved = conn.execute(
            "select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'"
        ).fetchone()[0]
        integrity = conn.execute("pragma integrity_check").fetchone()[0]
        foreign_keys = len(conn.execute("pragma foreign_key_check").fetchall())
        sources = conn.execute("select count(*) from source_documents").fetchone()[0]
        done = sum(statuses.get(x, 0) for x in ("STRUCTURED", "REVIEW_REQUIRED", "NO_TEXT"))
        return dict(done_pages=done, remaining_pages=TOTAL - done,
                    seen_pages=done + statuses.get("ERROR", 0),
                    error_pages=statuses.get("ERROR", 0),
                    machine_rows=rows,
                    structured_pages=statuses.get("STRUCTURED", 0),
                    review_required_pages=statuses.get("REVIEW_REQUIRED", 0),
                    integrity=integrity, foreign_key_errors=foreign_keys,
                    non_machine_drafts=approved, source_documents=sources)
    finally:
        conn.close()


def controller_pid_state(pid):
    """True: original/another active bulk controller; False: stale PID; None: unknown.

    Be conservative when the Windows process query fails; never delete its lock.
    """
    if not isinstance(pid, int) or pid <= 0 or sys.platform != "win32":
        return None
    query = ("$p=Get-CimInstance Win32_Process -Filter 'ProcessId=%d';"
             "if ($null -eq $p) { 'PDF_BULK_PID_ABSENT' } "
             "elseif ([string]::IsNullOrWhiteSpace($p.CommandLine)) "
             "{ 'PDF_BULK_PID_UNKNOWN' } "
             "else { $p.CommandLine }" % pid)
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", query],
            capture_output=True, text=True, encoding="utf8", errors="replace",
            timeout=18)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    output=result.stdout.strip()
    if output == "PDF_BULK_PID_ABSENT":
        return False
    if not output or output == "PDF_BULK_PID_UNKNOWN":
        return None
    return "run_pdf_full_bulk_resumable.py" in output.lower()


def bulk_ocr_child_active():
    """Check orphan OCR child before starting a new writer; None means unknown."""
    if sys.platform != "win32":
        return None
    query = (
        '$p=Get-CimInstance Win32_Process -Filter "Name = \'python.exe\'";'
        '$p | Where-Object { $_.CommandLine -like \'*run_pdf_corpus_*.py*\' '
        '-and $_.CommandLine -like \'*machine-all-14265-bulk-20261017*\' } '
        '| Select-Object -ExpandProperty ProcessId | ConvertTo-Json'
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", query],
            capture_output=True, text=True, encoding="utf8", errors="replace",
            timeout=18)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def acquire_mutex():
    """Process-held Windows file lock, released by OS even after power loss."""
    if sys.platform != "win32":
        raise RuntimeError("Windows controller required for D: project")
    import msvcrt

    if MUTEX.exists():
        handle = MUTEX.open("r+b")
    else:
        # This file stores no state; OS controls its lock.
        try:
            handle = MUTEX.open("x+b")
            handle.write(b"0")
            handle.flush()
        except FileExistsError:
            handle = MUTEX.open("r+b")
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        handle.close()
        raise RuntimeError("Another current bulk controller holds the OS owner lock") from exc
    return handle


def recover_stale_pid_file():
    if not LOCK.exists():
        return
    try:
        pid = int(LOCK.read_text(encoding="utf8").split()[0])
    except (OSError, ValueError, IndexError) as exc:
        raise RuntimeError("Unreadable PID lock: manual inspection required") from exc
    active = controller_pid_state(pid)
    if active is True:
        raise RuntimeError(f"Another controller is running (PID {pid}); refusing duplicate writer")
    if active is None:
        raise RuntimeError(f"Could not verify PID {pid} has exited; refusing lock recovery")
    # Mutex is already held by this process, so only one restart can reclaim.
    LOCK.unlink()


def load_frozen_parser_hashes():
    if not PARSER_HASHES.is_file():
        raise RuntimeError("Frozen parser fingerprint missing: do not restart without verification")
    state = json.loads(PARSER_HASHES.read_text(encoding="utf8"))
    hashes = state["source_code_sha256"]
    if len(hashes) != 8:
        raise RuntimeError("Unexpected frozen parser file list")
    mismatches = [p for p, digest in hashes.items()
                  if not (ROOT / p).is_file() or sha256(ROOT / p) != digest]
    if mismatches:
        raise RuntimeError("Frozen parser hash mismatch: " + ", ".join(mismatches))
    return hashes


def next_batch_number():
    """Never reuse an earlier log name, including a partially-written crash log."""
    numbers = []
    if LOGS.exists():
        for p in LOGS.glob("batch-*.log"):
            suffix = p.stem.removeprefix("batch-")
            if suffix.isdigit():
                numbers.append(int(suffix))
    return max(numbers, default=0) + 1


def validate_checkpoint(snapshot):
    if (snapshot["done_pages"] < INITIAL_PAGES or
        snapshot["machine_rows"] < INITIAL_ROWS or
        snapshot["done_pages"] > TOTAL or
        snapshot["seen_pages"] > TOTAL or
        snapshot["source_documents"] != 1349 or
        snapshot["integrity"] != "ok" or
        snapshot["foreign_key_errors"] != 0 or
        snapshot["non_machine_drafts"] != 0):
        raise RuntimeError("Invalid resume checkpoint / unapproved data; do not proceed")


def main():
    if not PROV.is_file() or not DB.is_file():
        raise RuntimeError("Prepared seed database or provenance missing")
    initial = json.loads(PROV.read_text(encoding="utf8"))
    if (initial["full_total_pages"] != TOTAL or
            initial["previously_done_unique_pages"] != INITIAL_PAGES or
            initial["previously_done_machine_drafts"] != INITIAL_ROWS):
        raise RuntimeError("Frozen seed provenance changed")

    # MUST check the old controller PID, even though it does not hold MUTEX yet.
    owner = acquire_mutex()
    owns_pid = False
    current_batch = None
    start = time.monotonic()
    base_done = 0
    last_error = None
    status = "RUNNING"
    no_progress = 0
    fatal_crashes = 0

    try:
        child_active = bulk_ocr_child_active()
        if child_active is not False:
            raise RuntimeError("Potential active/orphan OCR child; refusing second SQLite writer")
        recover_stale_pid_file()
        baseline_hashes = load_frozen_parser_hashes()
        fast_runner_hash = sha256(RUN)
        gpu_runner_hashes = {p:sha256(ROOT/p) for p in (
            "scripts/run_pdf_corpus_gpufirst.py",
            "scripts/pdf_cuda_runtime.py")}
        if GPU_ENABLE.exists() and not GPU_PYTHON.is_file():
            raise RuntimeError("GPU-enabled checkpoint but isolated GPU interpreter missing")
        # This add-on only skips expensive OCR on high-confidence drawing
        # pages; do not change any of the eight frozen OCR parser files.
        drawing_classifier_hashes = {p:sha256(ROOT/p) for p in (
            "scripts/pdf_drawing_ocr_screen.py",
            "scripts/pdf_drawing_preocr_apply.py")}
        LOGS.mkdir(parents=True, exist_ok=True)
        first = inspect()
        validate_checkpoint(first)
        base_done = first["done_pages"]
        # A previously crashed subprocess may have left many committed pages.
        # Record that evidence BEFORE this startup overwrites the old status.
        if STATE.is_file():
            prior_state = json.loads(STATE.read_text(encoding="utf8"))
            old_status = prior_state.get("status", "")
            if (old_status.startswith("BATCH_") and
                    old_status.endswith("_RETURN_3221225477")):
                prior_batch = prior_state.get("total_batches_started",
                                              prior_state.get("last_batch_started"))
                if not any(event.get("batch") == prior_batch for event in
                           read_crash_history(CRASH_HISTORY)):
                    append_crash_event(CRASH_HISTORY, first_unattempted_page(DB),
                                       ACCESS_VIOLATION, int(prior_batch),
                                       first["done_pages"])
        # No backup can make power loss impossible, but a verified SQLite
        # snapshot creates a separate recovery point for committed pages.
        safe_sqlite_snapshot(DB, SNAPSHOTS)
        cycle = next_batch_number()
        # Do not start if an earlier session requested a safe shutdown.
        if STOP.exists():
            status = "STOP_MARKER_PRESENT_RESUME_NOT_STARTED"
        else:
            # Exclusive PID lock; no overwrite and no second writer.
            with LOCK.open("x", encoding="utf8") as fh:
                fh.write(f"{os.getpid()} {utc()}\n")
            owns_pid = True
            while True:
                now = inspect()
                validate_checkpoint(now)
                if now["seen_pages"] >= TOTAL:
                    status = ("MACHINE_ATTEMPTS_COMPLETE_WITH_ERROR_PAGES"
                              if now["error_pages"] else
                              "ALL_UNIQUE_PAGES_MACHINE_ATTEMPTS_COMPLETE")
                    break
                if STOP.exists():
                    status = "STOP_REQUESTED_AFTER_PREVIOUS_BATCH"
                    break
                if any(sha256(ROOT / p) != h for p, h in baseline_hashes.items()):
                    status = "PARSER_SOURCE_CHANGED_REFUSE_TO_CONTINUE"
                    break
                if any(sha256(ROOT / p) != h for p,h in drawing_classifier_hashes.items()):
                    status = "DRAWING_SCREEN_CODE_CHANGED_REFUSE_TO_CONTINUE"
                    break
                if sha256(RUN)!=fast_runner_hash:
                    status = "FAST_FIRST_PARSER_CHANGED_REFUSE_TO_CONTINUE"
                    break
                if any(sha256(ROOT / p)!=h for p,h in gpu_runner_hashes.items()):
                    status = "GPU_PARSER_CHANGED_REFUSE_TO_CONTINUE"
                    break
                free = shutil.disk_usage("D:/").free
                if free < MIN_FREE_BYTES:
                    status = "LOW_DISK_SPACE_STOP"
                    break
                # Only the controller is writing at this moment; no child
                # OCR process has started. Skip is recorded as REVIEW_REQUIRED
                # with full source/page evidence, never an approved price.
                drawing_result = screen_and_apply(
                    DB, BASE/"drawing-preocr-pilot", inspect_limit=60)
                if drawing_result["newly_skipped_ocr"]:
                    now = inspect()
                    validate_checkpoint(now)
                gpu_active=(GPU_ENABLE.is_file() and not GPU_DISABLED.is_file())
                current_backend="GPU" if gpu_active else "CPU"
                current_batch = cycle
                state_write(dict(updated_utc=utc(), status="RUNNING_BATCH",
                    current_batch=cycle, ocr_backend=current_backend,
                    source_code_sha256=baseline_hashes,
                    drawing_classifier_sha256=drawing_classifier_hashes,
                    fast_first_parser_sha256=fast_runner_hash,
                    gpu_runner_sha256=gpu_runner_hashes,
                    last_drawing_preflight=drawing_result,
                    free_GiB=round(free / 1024 ** 3, 2), **now))
                if not CPU_PYTHON.is_file():
                    status="SYSTEM_CPU_PYTHON_MISSING_REFUSE_TO_CONTINUE"
                    break
                interpreter=str(GPU_PYTHON) if gpu_active else str(CPU_PYTHON)
                parser=GPU_RUN if gpu_active else RUN
                command = [interpreter, "-u", str(parser), "--output-dir", str(BASE),
                    "--priority", "price-first", "--max-pages", str(CHUNK),
                    "--resume", "--auto-orient",
                    "--ocr-on-unmatched", "--ocr-scale", "2.0"]
                # Deliberately do not --retry-errors automatically. Pages
                # quarantined for crashing must remain explicit review work.
                log = LOGS / f"batch-{cycle:04d}.log"
                with log.open("x", encoding="utf8") as sink:
                    proc = subprocess.run(command, cwd=ROOT,
                        stdin=subprocess.DEVNULL, stdout=sink,
                        stderr=subprocess.STDOUT, text=True,
                        encoding="utf8", errors="replace")
                after = inspect()
                validate_checkpoint(after)
                if proc.returncode:
                    last_error = log.read_text("utf8", errors="replace")[-1800:]
                    safe_sqlite_snapshot(DB, SNAPSHOTS)
                    if gpu_active:
                        # A GPU-specific DLL/VRAM/Paddle failure must NEVER
                        # stop long-term CPU coverage or mark a price page
                        # as successfully extracted. Page checkpoints are
                        # preserved; the CPU starts from the next page.
                        fallback=dict(utc=utc(),batch=cycle,
                                      returncode=proc.returncode,
                                      detail=last_error,
                                      next_backend="CPU",
                                      pending_gpu_review=True)
                        temp_fallback=GPU_DISABLED.with_suffix(".tmp")
                        temp_fallback.write_text(json.dumps(
                            fallback,ensure_ascii=False,indent=2),encoding="utf8")
                        os.replace(temp_fallback,GPU_DISABLED)
                        state_write(dict(updated_utc=utc(),
                            status="GPU_FAILED_FALLBACK_CPU_NEXT_BATCH",
                            current_batch=cycle,ocr_backend="GPU",
                            gpu_fallback=fallback,**after))
                        cycle += 1
                        continue
                    if proc.returncode & 0xFFFFFFFF != ACCESS_VIOLATION:
                        status = f"BATCH_{cycle}_RETURN_{proc.returncode}"
                        break
                    fatal_crashes += 1
                    page = first_unattempted_page(DB)
                    event, repeats = append_crash_event(
                        CRASH_HISTORY, page, proc.returncode, cycle,
                        after["done_pages"])
                    if page is None:
                        status = "ACCESS_VIOLATION_NO_NEXT_PAGE_DIAGNOSIS_REQUIRED"
                        break
                    if repeats >= 2:
                        # If two independent OCR child processes crash at
                        # the same uncommitted page, explicitly mark ERROR.
                        # Do NOT mark as processed or recovered pricing.
                        quarantine_repeated_crash(
                            DB, page, attempts=repeats,
                            returncode=proc.returncode)
                        event["quarantined"] = True
                        records = read_crash_history(CRASH_HISTORY)
                        records[-1]["quarantined"] = True
                        temp_history = CRASH_HISTORY.with_suffix(".tmp")
                        temp_history.write_text(
                            json.dumps(records, ensure_ascii=False, indent=2),
                            encoding="utf8")
                        os.replace(temp_history, CRASH_HISTORY)
                        no_progress = 0
                    # Keep going at most a bounded number of times in the
                    # same session. Reboot is NOT necessary to resume.
                    if fatal_crashes >= MAX_FATAL_CRASHES_PER_RUN:
                        status = "TOO_MANY_OCR_ACCESS_VIOLATIONS_REVIEW_REQUIRED"
                        break
                    state_write(dict(updated_utc=utc(),
                        status="ACCESS_VIOLATION_RETRY_OR_QUARANTINE",
                        crashed_batch=cycle, repeats_on_page=repeats,
                        failing_page=page, last_error=last_error,
                        **inspect()))
                    cycle += 1
                    continue
                safe_sqlite_snapshot(DB, SNAPSHOTS)
                if gpu_active and after["error_pages"]>now["error_pages"]:
                    # One or more GPU pages failed internally without process
                    # error; quarantine remains visible and future work goes
                    # back to the known CPU environment.
                    temp_fallback=GPU_DISABLED.with_suffix(".tmp")
                    temp_fallback.write_text(json.dumps(dict(
                        utc=utc(),batch=cycle,
                        new_error_pages=after["error_pages"]-now["error_pages"],
                        next_backend="CPU",
                        pending_gpu_review=True),ensure_ascii=False,indent=2),
                        encoding="utf8")
                    os.replace(temp_fallback,GPU_DISABLED)
                if after["done_pages"] <= now["done_pages"]:
                    no_progress += 1
                    if no_progress >= 2:
                        status = "NO_SUCCESSFUL_NEW_PAGES_IN_TWO_BATCHES"
                        break
                else:
                    no_progress = 0
                elapsed = time.monotonic() - start
                observed = after["done_pages"] - base_done
                speed = elapsed / max(observed, 1)
                state_write(dict(updated_utc=utc(), status="BATCH_COMPLETED",
                    completed_batches=cycle, elapsed_seconds=round(elapsed, 1),
                    observed_seconds_per_new_page=round(speed, 1),
                    ETA_hours_at_observed_rate=round(
                        speed * after["remaining_pages"] / 3600, 1),
                    source_code_sha256=baseline_hashes,
                    ocr_backend=current_backend,
                    gpu_disabled=GPU_DISABLED.exists(),
                    free_GiB=round(shutil.disk_usage("D:/").free / 1024 ** 3, 2),
                    latest_batch_log=str(log), **after))
                cycle += 1
    except Exception as exc:
        status = "ORCHESTRATOR_EXCEPTION"
        last_error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-2500:]}"
    finally:
        # A refused duplicate MUST NOT overwrite the live controller's state.
        try:
            if owns_pid:
                end = inspect()
                state_write(dict(updated_utc=utc(), status=status,
                    last_batch_started=current_batch, elapsed_seconds=round(
                        time.monotonic() - start, 1),
                    latest_error=last_error,
                    free_GiB=round(shutil.disk_usage("D:/").free / 1024 ** 3, 2),
                    **end))
                print(json.dumps(dict(status=status, last_batch_started=current_batch,
                                      **end), ensure_ascii=False, indent=2), flush=True)
        finally:
            if owns_pid:
                try:
                    current_pid = int(LOCK.read_text(encoding="utf8").split()[0])
                    if current_pid == os.getpid():
                        LOCK.unlink()
                except (FileNotFoundError, IndexError, ValueError):
                    pass
            owner.close()
    if status == "ORCHESTRATOR_EXCEPTION":
        raise RuntimeError(last_error)


if __name__ == "__main__":
    main()

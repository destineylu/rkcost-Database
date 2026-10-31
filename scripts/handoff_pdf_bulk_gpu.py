"""Single-use safe CPU-to-GPU controller handoff at the next 20-page boundary.

GPU was enabled only after isolated tests; don't start a second writer or
ignore any ambiguous lock. If all checks pass, start the main controller, which
uses GPU and persists CPU-fallback status on GPU process failure.
"""
from __future__ import annotations
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import control_pdf_full_bulk as control
import run_pdf_full_bulk_resumable as runner

LOG=runner.BASE/"gpu-production-handoff.log"
RESULT=runner.BASE/"gpu-production-handoff-result.json"
MAX_WAIT=1800

def log(message):
    with LOG.open("a",encoding="utf8") as f:
        f.write(datetime.now(timezone.utc).isoformat()+" "+message+"\n")

def main():
    log("START: wait for old CPU controller graceful stop at batch boundary")
    limit=time.monotonic()+MAX_WAIT
    saw_controller=False
    while time.monotonic()<limit:
        running=control.active_controller()
        if running is None:
            log("HALT: cannot prove old writer stopped")
            return 2
        if running:
            saw_controller=True
            time.sleep(10)
            continue
        try:
            last=json.loads(runner.STATE.read_text(encoding="utf8"))
            if last.get("status")!="STOP_REQUESTED_AFTER_PREVIOUS_BATCH":
                log("HALT: old controller did not stop gracefully: "+str(last.get("status")))
                return 3
            if not runner.GPU_ENABLE.is_file() or runner.GPU_DISABLED.exists():
                log("HALT: GPU not enabled or disabled after error")
                return 4
            conf=json.loads(runner.GPU_ENABLE.read_text(encoding="utf8"))
            for rel,digest in conf["gpu_runner_hashes"].items():
                p=runner.ROOT/rel
                with p.open("rb") as data:
                    actual=hashlib.file_digest(data,"sha256").hexdigest()
                if actual!=digest:
                    log("HALT: GPU version checksum mismatch: "+rel)
                    return 5
            runner.load_frozen_parser_hashes()
            runner.validate_checkpoint(runner.inspect())
            if not runner.GPU_PYTHON.is_file():
                log("HALT: GPU venv Python missing")
                return 6
            log("SAFE TO START: verified old controller gone, source parser frozen, GPU enabled")
            # Controller MUST run in the original system CPU Python.
            # Only its GPU OCR subprocess may use the isolated CUDA venv.
            cpu_python=Path(sys.base_prefix)/"python.exe"
            if not cpu_python.is_file():
                log("HALT: original system Python missing")
                return 10
            launched=subprocess.run(
                [str(cpu_python),str(runner.ROOT/"scripts/control_pdf_full_bulk.py"),"start"],
                cwd=runner.ROOT,capture_output=True,text=True,
                encoding="utf8",errors="replace",timeout=75)
            log("controller-launch-returncode="+str(launched.returncode)+
                " message="+launched.stdout[-300:]+launched.stderr[-300:])
            if launched.returncode:
                return 11
            time.sleep(7)
            active=control.active_controller()
            new_state=json.loads(runner.STATE.read_text(encoding="utf8"))
            record=dict(at_utc=datetime.now(timezone.utc).isoformat(),
                        previous_cpu_seen=saw_controller, new_controller_active=active,
                        new_controller_state=new_state.get("status"),
                        new_ocr_backend=new_state.get("ocr_backend"),
                        database_approved_rows=runner.inspect()["non_machine_drafts"])
            RESULT.write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf8")
            log("RESULT "+json.dumps(record,ensure_ascii=False))
            return 0 if active is True and record["new_ocr_backend"]=="GPU" else 7
        except Exception as e:
            log(f"HALT {type(e).__name__}: {e}")
            return 8
    log("TIMEOUT waiting for graceful stop; no duplicate OCR writer launched")
    return 9

if __name__=="__main__":
    sys.exit(main())

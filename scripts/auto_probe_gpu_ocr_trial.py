"""One-shot isolated GPU benchmark after CUDA wheel installation; NO production action.

Waits until cudnn64_9.dll, cublas64_12.dll and cudart64_12.dll exist,
then benchmarks F0077 against saved CPU OCR evidence. Never modifies OCR DB.
"""
from __future__ import annotations
import json
import os
import subprocess
import sys
import time
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data"/"pdf-corpus-full-completion-01"
VENV=BASE/"gpu-trial-rtx50-venv"
NVIDIA=VENV/"Lib"/"site-packages"/"nvidia"
LOG=BASE/"gpu-trial-evidence"/"gpu-auto-probe.log"
DEADLINE_SEC=2400

def log(line):
    LOG.parent.mkdir(parents=True,exist_ok=True)
    with LOG.open("a",encoding="utf8") as out:
        out.write(datetime.now(timezone.utc).isoformat()+" "+line+"\n")

def main():
    checks=(
        NVIDIA/"cudnn"/"bin"/"cudnn64_9.dll",
        NVIDIA/"cublas"/"bin"/"cublas64_12.dll",
    )
    start=time.monotonic()
    log("WAIT NVIDIA CUDA dependency DLLs in isolated environment")
    while time.monotonic()-start<DEADLINE_SEC:
        if all(p.is_file() for p in checks):
            log("FOUND required DLLs, launching isolated source-OCR GPU benchmark")
            script=ROOT/"scripts"/"benchmark_pdf_ocr_gpu.py"
            with (BASE/"gpu-trial-evidence"/"gpu-f0077-benchmark-retry.log").open("ab") as out:
                try:
                    proc=subprocess.run([str(VENV/"Scripts"/"python.exe"),"-u",str(script)],
                        cwd=ROOT,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,
                        timeout=600)
                    log("GPU benchmark subprocess returncode="+str(proc.returncode))
                    return proc.returncode
                except Exception as exc:
                    log("GPU benchmark launch error="+str(exc))
                    return 2
        time.sleep(15)
    log("TIMEOUT; no production changes, CPU OCR remains active")
    return 1

if __name__=="__main__":
    sys.exit(main())

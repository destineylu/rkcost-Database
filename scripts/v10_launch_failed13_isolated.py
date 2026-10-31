"""Launch isolated CPU low-resolution retry of exactly 13 original failed pages.

Existing full machine database is read-only; no original parser modules are
changed. A detached Windows job writes to independent output and a log.
"""
from __future__ import annotations
import json,sqlite3,subprocess,sys,os
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
OUT=QA/"error-retry-isolated"
def main():
    with sqlite3.connect("file:"+(BASE/"machine-drafts.sqlite3").resolve().as_posix()+"?mode=ro",uri=True) as c:
        rows=c.execute("select source_id,page_number from machine_page_checkpoint where status='ERROR'").fetchall()
    if len(rows)!=13 or any(n!=1 for sid,n in rows) or len({sid for sid,n in rows})!=13:
        raise ValueError("13-page frozen ERROR set not as expected")
    marker=QA/"error-13-retry-launch.json"
    if marker.exists():
        raise RuntimeError("A retry launch already exists, check it before relaunching")
    args=[str(Path(sys.executable)),"-u",str(ROOT/"scripts/run_pdf_corpus_full.py"),
          "--mode","ocr","--ocr-scale","1.0","--max-pages","13",
          "--only-page","1","--resume",
          "--output-dir",str(OUT)]
    for sid,_ in sorted(rows):args+=["--only-source",sid]
    log=QA/"error-13-isolated-retry.log"
    with log.open("ab") as stream:
        p=subprocess.Popen(args,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=stream,
             stderr=subprocess.STDOUT,
             creationflags=subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP,
             close_fds=True)
    data=dict(pid=p.pid,start_utc=datetime.now(timezone.utc).isoformat(),
              error_source_ids=sorted(sid for sid,n in rows),command=args,
              log=str(log),isolated_db=str(OUT/"machine-drafts.sqlite3"),
              original_machine_database_unchanged=True,
              no_price_approval=True)
    marker.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(data,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

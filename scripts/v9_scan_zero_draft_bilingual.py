"""Read-only V9 discovery across all committed zero-draft OCR pages.

No reruns of OCR, no changes to the frozen parser, live database, QA scores,
or approved price records. Only discover strict candidates for source review.
"""
from __future__ import annotations
from collections import Counter
from contextlib import closing
import csv
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sqlite3

from run_pdf_corpus_full import DATA
from v9_bilingual_price_grid import parse

BASE=DATA/"machine-all-14265-bulk-20261017"
OUT=DATA/"v9-isolated-audit-20261018"
DB=BASE/"machine-drafts.sqlite3"

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",
                                 uri=True,timeout=30)) as conn:
        pages=conn.execute("""select source_id,page_number,source_sha256,ocr_json,draft_count,
              status from machine_page_checkpoint
              where ocr_json is not null and draft_count=0 and status='REVIEW_REQUIRED'
              order by source_id,page_number""").fetchall()
    successes=[]
    rejected=Counter()
    missing=0
    for sid,n,sha,path,count,status in pages:
        p=Path(path)
        if not p.is_file():
            missing+=1;continue
        try:
            candidates,audit=parse(json.loads(p.read_text(encoding="utf8")),
                source_id=sid,page_number=n,source_sha256=sha)
        except (ValueError,OSError,TypeError) as exc:
            rejected["INPUT_ERROR_"+type(exc).__name__]+=1;continue
        rejected[audit["reason"]]+=1
        if not candidates:continue
        successes.append(dict(source_id=sid,page_number=n,
            source_sha256=sha,ocr_json=str(p),ocr_json_sha256="NOT_YET_CHECKED",
            discovered_rows=len(candidates),review_rows=audit.get("review_rows"),
            validated_against_native_pdf=False,
            candidate_ordinal_list=";".join(x["printed_ordinal"] for x in candidates),
            review_status="NEEDS_SOURCE_NATIVE_AND_VISUAL_COMPARISON"))
    stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    file=OUT/f"v9-scan-zero-draft-{stamp}.csv"
    with file.open("x",encoding="utf-8-sig",newline="") as f:
        fields=["source_id","page_number","source_sha256","ocr_json","ocr_json_sha256",
               "discovered_rows","review_rows","validated_against_native_pdf",
               "candidate_ordinal_list","review_status"]
        wr=csv.DictWriter(f,fieldnames=fields);wr.writeheader();wr.writerows(successes)
    summary=dict(generated_utc=datetime.now(timezone.utc).isoformat(),
        scope="read_only_all_committed_zero_draft_ocr",
        input_pages=len(pages),source_ocr_missing=missing,
        candidate_pages=len(successes),
        candidate_machine_drafts=sum(x["discovered_rows"] for x in successes),
        provisional_not_price_approved=True,
        false_positive_rate_unmeasured=True,
        decline_counts=dict(rejected),
        candidate_document_ids=sorted(set(x["source_id"] for x in successes)),
        scan_output=str(file),live_database_unchanged=True)
    report=OUT/f"v9-scan-zero-draft-summary-{stamp}.json"
    report.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()

"""Conservative pre-OCR drawing screen used by the bulk controller between batches.

No changes to frozen parser. Screened pages are REVIEW_REQUIRED, not approved
prices. Only OCR is skipped and uncertain pages always keep normal OCR.
"""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import asdict
from datetime import datetime,timezone
from pathlib import Path
import pymupdf
from run_pdf_corpus_full import sha256,safe_source,sources,quote_priority
from pdf_drawing_ocr_screen import classify_page,DRAWING_TITLE,PRICE_FILENAME

METHOD="PREOCR_SKIP_DRAWING_V1"
REASON="DRAWING_NO_PRICE_CANDIDATE_UNVERIFIED"

def screen_and_apply(db:Path,ledger_dir:Path,*,inspect_limit=60,skip_limit=60):
    """Call only from the sole controller when OCR subprocess is stopped."""
    conn=sqlite3.connect(db,timeout=30)
    try:
        conn.execute("pragma foreign_keys=on")
        if conn.execute("pragma quick_check").fetchone()[0]!="ok":
            raise RuntimeError("Invalid SQLite; cannot screen")
        if conn.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]:
            raise RuntimeError("Unexpected approved rows")
        already={r[0] for r in conn.execute("select page_key from machine_page_checkpoint")}
        candidates=[]
        for src in sorted(sources().values(),key=quote_priority):
            for page in range(1,src["count"]+1):
                key=f"{src['sha']}:{page}"
                if key not in already:
                    candidates.append((src,page,key))
                    if len(candidates)>=inspect_limit:break
            if len(candidates)>=inspect_limit:break
        audit=[]
        verified=set()
        skip_count=0
        start=time.monotonic()
        for src,page,key in candidates:
            filename=Path(src["rel"]).name
            if not DRAWING_TITLE.search(filename) or PRICE_FILENAME.search(filename):
                continue
            try:
                path=safe_source(src["rel"])
                if src["sha"] not in verified:
                    if sha256(path)!=src["sha"]:
                        raise ValueError("SOURCE_SHA_MISMATCH")
                    verified.add(src["sha"])
                with pymupdf.open(path) as doc:
                    result=classify_page(filename,doc[page-1])
            except Exception as exc:
                audit.append(dict(page_key=key,source_id=src["id"],page=page,
                    decision="KEEP_OCR",reason="SCREENING_ERROR",
                    detail=str(exc)[:140]))
                continue
            evidence=asdict(result)
            audit.append(dict(page_key=key,source_id=src["id"],page=page,
                decision=result.decision,reason=result.reason,detail=evidence))
            if result.decision!="SKIP_DRAWING_OCR_CANDIDATE" or skip_count>=skip_limit:
                continue
            reason=json.dumps(dict(reason=REASON,only_ocr_skipped=True,
                visual_price_absence_not_proven=True,
                source_pdf_sha256=src["sha"],precheck=evidence),
                ensure_ascii=False)
            with conn:
                cur=conn.execute("""insert or ignore into machine_page_checkpoint(
                    page_key,source_sha256,source_id,page_number,status,method,
                    native_text_chars,draft_count,review_reason,error,attempts,
                    elapsed_ms,updated_at)
                    values(?,?,?,?,?,?,?,?,?,?,?,?,current_timestamp)""",
                    (key,src["sha"],src["id"],page,"REVIEW_REQUIRED",
                     METHOD,result.native_text_chars,0,reason,None,1,
                     int((time.monotonic()-start)*1000)))
                skip_count+=cur.rowcount
        if audit:
            ledger_dir.mkdir(parents=True,exist_ok=True)
            with (ledger_dir/"drawing-preocr-screen.jsonl").open("a",encoding="utf8") as out:
                for event in audit:
                    out.write(json.dumps(dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),**event),
                                        ensure_ascii=False)+"\n")
        return dict(candidates_examined=len(candidates),
                    drawing_titles_inspected=len(audit),
                    newly_skipped_ocr=skip_count,
                    classification_errors=sum(r["reason"]=="SCREENING_ERROR" for r in audit),
                    seconds=round(time.monotonic()-start,2),
                    price_records_created=0)
    finally:
        conn.close()

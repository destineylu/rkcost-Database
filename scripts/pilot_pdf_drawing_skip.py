"""Read-only, deterministic pilot on real PDFs before enabling any skip policy.

Uses the current machine DB checkpoints only for sampling; NO writes to DB,
NO writes to running parser, and never asks PaddleOCR to start.
"""
from __future__ import annotations
import argparse,csv,json,sqlite3,sys,time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
import pymupdf
from run_pdf_corpus_full import ROOT,DATA,sha256,sources,quote_priority
from pdf_drawing_ocr_screen import classify_page

BASE=DATA/"machine-all-14265-bulk-20261017"
DB=BASE/"machine-drafts.sqlite3"
OUT=BASE/"drawing-preocr-pilot"

def run(next_limit=35,recent_limit=35):
    OUT.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(f"file:{DB.resolve().as_posix()}?mode=ro",uri=True,timeout=30) as c:
        existing={r[0] for r in c.execute("select page_key from machine_page_checkpoint")}
        recent=c.execute("""select source_sha256,page_number,status from
            machine_page_checkpoint where status!='ERROR'
            order by updated_at desc limit ?""",(recent_limit,)).fetchall()
    indexed=sources()
    upcoming=[]
    for s in sorted(indexed.values(),key=quote_priority):
        for p in range(1,s["count"]+1):
            if f"{s['sha']}:{p}" not in existing:
                upcoming.append((s["sha"],p,"UNSEEN"))
                if len(upcoming)>=next_limit:break
        if len(upcoming)>=next_limit:break
    planned=upcoming+[(sha,p,"RECENT_ALREADY_OCR") for sha,p,_ in recent]
    output=[]
    for i,(sha,p,kind) in enumerate(planned,1):
        s=indexed[sha]
        path=ROOT/s["rel"]
        if not path.is_file():
            output.append(dict(sample=kind,source_id=s["id"],page=p,
                               decision="KEEP_OCR",reason="MISSING_SOURCE"))
            continue
        t=time.monotonic()
        try:
            with pymupdf.open(path) as doc:
                classification=classify_page(path.name,doc[p-1])
        except Exception as exc:
            output.append(dict(sample=kind,source_id=s["id"],page=p,
                               decision="KEEP_OCR",reason="SCREENING_EXCEPTION_"+type(exc).__name__))
            continue
        data=dict(sample=kind,source_id=s["id"],page=p,source_sha256=sha,
                  source_path=s["rel"],**asdict(classification),
                  screen_elapsed_ms=round((time.monotonic()-t)*1000,1))
        output.append(data)
        if i%10==0:
            print("SCREENED",i,len(planned),flush=True)
    with (OUT/"real-source-safety-pilot.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(output[0]))
        writer.writeheader();writer.writerows(output)
    summary=dict(samples=len(output),next_pages=next_limit,recent_pages=recent_limit,
                 decisions=dict(Counter(r["decision"] for r in output)),
                 skipped_unseen=sum(r.get("sample")=="UNSEEN" and r["decision"]=="SKIP_DRAWING_OCR_CANDIDATE" for r in output),
                 current_production_parser_unmodified=True,
                 current_running_database_unmodified=True,
                 output_file=str(OUT/"real-source-safety-pilot.csv"))
    (OUT/"real-source-safety-pilot-summary.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    for r in output:
        if r["decision"]=="SKIP_DRAWING_OCR_CANDIDATE":
            print("CANDIDATE",r["source_id"],r["page"],
                  r.get("document_filename"),r.get("drawing_vectors"),r.get("screen_elapsed_ms"))
if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--next",type=int,default=35)
    ap.add_argument("--recent",type=int,default=35)
    args=ap.parse_args()
    run(args.next,args.recent)

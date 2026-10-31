"""Validate that 13 machine ERROR PDFs are reachable/renderable independently.
Does not retry or overwrite any OCR output. No human visual sign-off.
"""
from __future__ import annotations
import csv,sqlite3,hashlib,json
from datetime import datetime,timezone
from pathlib import Path
try:import pymupdf
except ImportError:import fitz as pymupdf
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
OUT=BASE/"quality-precision-20261019"
def run():
    with sqlite3.connect("file:"+(BASE/"machine-drafts.sqlite3").resolve().as_posix()+"?mode=ro",uri=True) as db:
        rows=db.execute("""
          select c.source_id,c.page_number,c.source_sha256,d.source_path,c.error
          from machine_page_checkpoint c join source_documents d on c.source_sha256=d.sha
          where c.status='ERROR' order by c.source_id
        """).fetchall()
    if len(rows)!=13:raise ValueError("13-page error baseline changed")
    check=[]
    for sid,n,sha,path,error in rows:
        info=dict(source_id=sid,page=n,source_pdf=path,
                  expected_sha256=sha,sha256_match=False,
                  opens_as_pdf=False,renders_as_image=False,
                  native_chars=0,error_original=error or "",
                  source_visual_human_verified=False)
        try:
            h=hashlib.sha256()
            with open(path,"rb") as f:
                while chunk:=f.read(1024*1024):h.update(chunk)
            info["sha256_match"]=h.hexdigest()==sha
            if not info["sha256_match"]:raise ValueError("Source file changed")
            with pymupdf.open(path) as pdf:
                pg=pdf[n-1]
                info["opens_as_pdf"]=True
                info["native_chars"]=len(pg.get_text("text"))
                pix=pg.get_pixmap(matrix=pymupdf.Matrix(.35,.35),alpha=False)
                info["renders_as_image"]=pix.width>0 and pix.height>0
                info["thumbnail_dims"]=f"{pix.width}x{pix.height}"
        except Exception as e:
            info["independent_read_error"]=str(e)[:180]
        check.append(info)
    target=OUT/"failed-source-pages-open-render-check.csv"
    tmp=target.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(check[0]),extrasaction="ignore");w.writeheader();w.writerows(check)
    tmp.replace(target)
    summary=dict(utc=datetime.now(timezone.utc).isoformat(),failed_pages=len(check),
        original_sha_verified=sum(r["sha256_match"] for r in check),
        source_pdf_opened=sum(r["opens_as_pdf"] for r in check),
        source_page_rendered=sum(r["renders_as_image"] for r in check),
        retry_machine_ocr_still_required=True,
        source_image_human_review_not_done=True,
        machine_db_unmodified=True)
    (OUT/"failed-source-pages-source-readability-summary.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

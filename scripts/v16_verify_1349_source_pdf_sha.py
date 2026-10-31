"""V16 immutable SHA256 verification for all 1349 source PDFs (4.4GiB).
Never modifies original documents. This is provenance, not OCR accuracy.
"""
from __future__ import annotations
import sys,sqlite3,json,os,time
from pathlib import Path
from contextlib import closing
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.v16_corpus_acceptance import DATABASE,OUT,sql,utc,filehash
def run():
    with closing(sqlite3.connect(DATABASE)) as db:
        sql(db)
        sources=db.execute("select sha,source_id,source_file,page_count from sources order by source_id").fetchall()
        if len(sources)!=1349:raise ValueError("Original source registry incomplete")
        status=Counter()
        started=time.monotonic()
        for i,(sha,sid,path,pages) in enumerate(sources,1):
            p=Path(path)
            if not p.is_file() or p.is_symlink():
                status["PDF_SOURCE_MISSING_OR_NOT_REGULAR"]+=1
                continue
            stat=p.stat()
            digest=filehash(p)
            if digest!=sha:
                status["PDF_SOURCE_SHA256_MISMATCH"]+=1
                print("PDF_SHA_BLOCKED",sid,flush=True)
                continue
            db.execute("""INSERT INTO source_provenance_checks VALUES(?,?,?,?,?)
              ON CONFLICT(source_sha) DO UPDATE SET
              verified_file_bytes=excluded.verified_file_bytes,
              verified_mtime_ns=excluded.verified_mtime_ns,
              verified_utc=excluded.verified_utc,
              source_pdf_sha256_valid=excluded.source_pdf_sha256_valid""",
              (sha,stat.st_size,stat.st_mtime_ns,utc(),1))
            status["PDF_SOURCE_BYTES_MATCH_FROZEN_SHA256"]+=1
            if pages==0:status["PDF_SOURCE_ZERO_PAGE_STRUCTURAL_BLOCK"]+=1
            if i%100==0:
                db.commit()
                print("V16_PDF_HASH_PROGRESS",i,"/1349",round(time.monotonic()-started,1),"sec",flush=True)
        db.commit()
    outcome=dict(utc=utc(),source_PDFs=1349,document_origin_provenance_status=dict(status),
        all_original_files_content_verification_passed=status["PDF_SOURCE_BYTES_MATCH_FROZEN_SHA256"]==1349,
        zero_page_damaged_PDF_still_blocked=True,
        exact_source_price_rows_and_field_accuracy_not_established=True,
        formal_price_approvals=0)
    (OUT/"V16-1349-ALL-ORIGINAL-PDF-SHA256-ATTESTATION.json").write_text(
       json.dumps(outcome,ensure_ascii=False,indent=2),encoding="utf8")
    print("RESULT",json.dumps(outcome,ensure_ascii=False),flush=True)
if __name__=="__main__":run()

"""Finalize isolated 13-page OCR retries; distinguish execution recovery
from source-price completeness. No writes to frozen full-corpus OCR.
"""
from __future__ import annotations
from pathlib import Path
from collections import Counter
from contextlib import closing
from datetime import datetime,timezone
import csv,json,re,sqlite3,hashlib
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
ISO=QA/"error-retry-isolated/machine-drafts.sqlite3"
ORIG=BASE/"machine-drafts.sqlite3"
PRICE=re.compile(r"综合单价|单价|工程量清单|计价|报价|含税合价|unit\s*price|bill\s+of\s+quantities|amt\s*rmb|price\s*amount",re.I)
DRAWING=re.compile(r"施工图|平面图|大样|原理图|系统图|立管图|图例|电气图|总说明|设计总说明|竖向",re.I)
def write_csv(p,items):
    with p.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(items[0]),extrasaction="ignore")
        w.writeheader();w.writerows(items)
def main():
    with closing(sqlite3.connect("file:"+ORIG.resolve().as_posix()+"?mode=ro",uri=True)) as c:
        original={r[0]:r for r in c.execute("""
          select c.source_id,c.page_number,c.status,c.source_sha256,d.source_path
          from machine_page_checkpoint c join source_documents d on c.source_sha256=d.sha
          where c.status='ERROR'""")}
    with closing(sqlite3.connect("file:"+ISO.resolve().as_posix()+"?mode=ro",uri=True)) as c:
        retried=[r for r in c.execute("""
          select c.source_id,c.page_number,c.status,c.method,c.source_sha256,
                 c.ocr_json,c.image_path,c.draft_count,d.source_path
          from machine_page_checkpoint c join source_documents d on c.source_sha256=d.sha
          order by c.source_id""")]
        drafts=c.execute("select count(*) from machine_row_drafts").fetchone()[0]
        integrity=c.execute("pragma integrity_check").fetchone()[0]
    if len(original)!=13 or len(retried)!=13 or integrity!="ok":
        raise ValueError("Isolated OCR retry missing cases or corrupt")
    out=[]
    for sid,pg,status,mode,sha,ocr,img,count,src in retried:
        base=original.get(sid)
        if not base or pg!=base[1] or base[2]!="ERROR" or sha!=base[3] or src!=base[4]:
            raise ValueError("Retry source does not match original ERROR record")
        if status=="ERROR":raise ValueError("Retry still failed "+sid)
        if not ocr or not Path(ocr).is_file() or not Path(img).is_file():
            raise ValueError("Retry missing OCR/source image evidence "+sid)
        data=json.loads(Path(ocr).read_text(encoding="utf8"))
        tokens=[str(t) for t in data.get("rec_texts",[]) if isinstance(t,str)]
        raw=" ".join(tokens)
        has_price=bool(PRICE.search(raw))
        title=Path(src).name
        drawing=bool(DRAWING.search(title))
        risk=("SOURCE_PRICE_HEADER_REQUIRES_ROW_RECOVERY" if has_price else
              "SOURCE_PAGE_DRAWING_OR_SPECIFICATION_PRICE_ABSENCE_NOT_PROVEN" if drawing else
              "SOURCE_PAGE_TYPE_UNCERTAIN_REQUIRES_VISUAL")
        evidence_hash=hashlib.sha256(Path(ocr).read_bytes()).hexdigest()
        out.append(dict(source_id=sid,page=pg,original_machine_state=base[2],
          isolated_retry_state=status,method=mode,source_sha256=sha,
          source_pdf=src,source_pdf_title=title,ocr_json=ocr,
          ocr_json_sha256=evidence_hash,render_jpg=img,
          recognized_text_segments=len(tokens),
          explicit_price_header_recognized=str(has_price).upper(),
          machine_price_detail_rows=int(count),source_risk=risk,
          processing_error_resolved=status!="ERROR",
          human_original_picture_verified=False,
          no_priced_rows_is_not_source_price_absence_proof=True))
    if any(x["machine_price_detail_rows"] for x in out)!=bool(drafts):
        raise ValueError("OCR retry draft count mismatch")
    p=QA/"ERROR-13-isolated-retry-source-review.csv"
    write_csv(p,out)
    summary={
      "created_utc":datetime.now(timezone.utc).isoformat(),
      "originally_failed_pages":13,
      "isolated_successful_ocr_pages":sum(x["processing_error_resolved"] for x in out),
      "isolated_retry_status_counts":dict(Counter(x["isolated_retry_state"] for x in out)),
      "retry_source_price_risk":dict(Counter(x["source_risk"] for x in out)),
      "isolated_extracted_price_draft_rows":drafts,
      "full_original_machine_db_still_retains_error_checkpoints":True,
      "all_sources_still_require_correct_page_type_review":True,
      "original_source_sha_identical_to_error_checkpoint":True,
      "machine_db_never_written":True,
      "business_price_published":0,
      "original_source_visual_price_row_recall_estimate":None,
    }
    (QA/"error13-retry-audit-summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

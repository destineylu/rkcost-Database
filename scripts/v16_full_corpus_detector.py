"""V16 continuous, restartable independent OCR-v6 page-layout scan for ALL 14,265 pages.

The first 1,501 V14 source-image scans are reused, while all other pages
are independently detected with OFFLINE PP-OCRv6_medium_det. Missing original
OCR renderings are re-rendered from verified original PDF (including ERROR
and structured native-text pages). File source and page raster sha256 are
verified. A new detection box is evidence of TEXT ONLY, not a priced line.

Run with:
  PYTHONPATH=runtime/v13-paddlex-3.7.2 python -u scripts/v16_full_corpus_detector.py
    --max-new-pages 14265 --max-minutes 45

All files written beneath v16-full-source-acceptance. Sidecar SQLite commits
one page at a time; no original machine OCR/V9/Registry writes or approval.
"""
from __future__ import annotations
from collections import Counter
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
import argparse,os,sqlite3,json,gzip,time,sys,shutil
from PIL import Image
from paddlex import create_predictor
import pypdfium2 as pdfium
import psutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.v16_corpus_acceptance import DATABASE,OUT,ROOT,BASE,utc,filehash,status,sql

MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_det"
RENDERS=OUT/"re-rendered-source-pages"
DET_EVIDENCE=OUT/"independent-page-detection-evidence"
RENDERS.mkdir(parents=True,exist_ok=True)
DET_EVIDENCE.mkdir(parents=True,exist_ok=True)
LOCK=OUT/"v16-independence-run.lock.json"

def mutex():
    data=dict(pid=os.getpid(),created_at=utc(),executable=sys.executable)
    for retry in range(2):
        try:
            with LOCK.open("x",encoding="utf8") as f:json.dump(data,f)
            return
        except FileExistsError:
            try:old=json.loads(LOCK.read_text("utf8"))
            except (ValueError,OSError):raise RuntimeError("Corrupt V16 safety run lock")
            pid=old.get("pid")
            if pid and psutil.pid_exists(pid):
                raise RuntimeError(f"V16 detector already running, PID {pid}")
            if retry==0:
                LOCK.unlink()
                continue
            raise
def unlock():
    if LOCK.is_file():
        try:
            data=json.loads(LOCK.read_text("utf8"))
            if data.get("pid")==os.getpid():LOCK.unlink()
        except (ValueError,OSError):pass
def verified_pdf(db,sha):
    row=db.execute("SELECT source_file FROM sources WHERE sha=?",(sha,)).fetchone()
    if not row:raise ValueError("Unknown source SHA")
    source=Path(row[0])
    if not source.is_file() or source.is_symlink():
        raise ValueError("Original source PDF missing/not regular")
    s=source.stat()
    prior=db.execute("""SELECT verified_file_bytes,verified_mtime_ns,source_pdf_sha256_valid
               FROM source_provenance_checks WHERE source_sha=?""",(sha,)).fetchone()
    if prior and (prior[0],prior[1],prior[2])==(s.st_size,s.st_mtime_ns,1):
        return source
    if filehash(source)!=sha:
        raise ValueError("Source original PDF SHA256 changed: "+str(source))
    db.execute("""INSERT INTO source_provenance_checks VALUES(?,?,?,?,?)
        ON CONFLICT(source_sha) DO UPDATE SET
        verified_file_bytes=excluded.verified_file_bytes,
        verified_mtime_ns=excluded.verified_mtime_ns,
        verified_utc=excluded.verified_utc,
        source_pdf_sha256_valid=excluded.source_pdf_sha256_valid""",
        (sha,s.st_size,s.st_mtime_ns,utc(),1))
    db.commit()
    return source
def source_raster(page,original_path,original_sha,source_file,source_sha):
    if original_path and original_sha:
        f=Path(original_path)
        if f.is_file():
            if filehash(f)!=original_sha:
                raise ValueError("Original machine raster SHA changed")
            return f,original_sha,"FROZEN_MACHINE_JPEG"
    out=RENDERS/(source_sha[:24]+"-p"+str(page).zfill(5)+"-v16.jpg")
    if out.is_file():
        return out,filehash(out),"ISOLATED_RE_RENDER_FROM_SOURCE_PDF"
    doc=pdfium.PdfDocument(str(source_file))
    try:
        if page<1 or page>len(doc):
            raise ValueError("Requested page missing in original PDF")
        im=doc[page-1].render(scale=2.0).to_pil().convert("RGB")
        tmp=out.with_suffix(".tmp")
        im.save(tmp,format="JPEG",quality=91)
        os.replace(tmp,out)
        return out,filehash(out),"ISOLATED_RE_RENDER_FROM_SOURCE_PDF"
    finally:doc.close()
def novel(poly,old):
    if not old:return True
    b=bounds(poly)
    x=(b[0]+b[2])/2;y=(b[1]+b[3])/2
    ww=max(8,b[2]-b[0]);hh=max(7,b[3]-b[1])
    for t in old:
        inter=max(0,min(b[2],t[2])-max(b[0],t[0]))*max(0,min(b[3],t[3])-max(b[1],t[1]))
        if inter:
            area1=max(1,(b[2]-b[0])*(b[3]-b[1]))
            area2=max(1,(t[2]-t[0])*(t[3]-t[1]))
            if inter/(area1+area2-inter)>=.20:return False
        if abs((t[0]+t[2])/2-x)<=min(30,ww*.4) and abs((t[1]+t[3])/2-y)<=min(14,hh*.5):
            return False
    return True
def bounds(poly):
    xs=[float(p[0]) for p in poly];ys=[float(p[1]) for p in poly]
    return [min(xs),min(ys),max(xs),max(ys)]
def original_boxes(ocr_json):
    if not ocr_json or not Path(ocr_json).is_file():return []
    raw=json.loads(Path(ocr_json).read_text("utf8"))
    return [list(map(float,b[:4])) for b in raw.get("rec_boxes",[])
            if isinstance(b,(tuple,list)) and len(b)>=4]
def execute(model,db,item):
    key,sha,sid,page,original,imgsha,jsonpath=item
    source=verified_pdf(db,sha)
    raster,render_sha,origin=source_raster(page,original,imgsha,source,sha)
    existing=original_boxes(jsonpath)
    predictions=list(model.predict(input=str(raster)))
    if len(predictions)!=1:raise ValueError("Independent text detector returned invalid batch")
    raw=predictions[0].json.get("res",predictions[0].json)
    polygons=raw.get("dt_polys",[])
    scores=raw.get("dt_scores",[])
    if len(polygons)!=len(scores):raise ValueError("Detector polygon/score mismatch")
    new=[]
    for poly,score in zip(polygons,scores):
        pts=poly.tolist() if hasattr(poly,"tolist") else poly
        b=bounds(pts)
        if novel(pts,existing):
            new.append(dict(bbox=[round(v,2) for v in b],
                score=round(float(score),5)))
    proof=dict(version="V16_OFFLINE_INDEPENDENT_PAGE_LAYOUT_01",
       source_id=sid,page=page,page_key=key,source_sha256=sha,
       rendered_raster_path=str(raster),rendered_raster_sha256=render_sha,
       raster_origin=origin,model_name="PP-OCRv6_medium_det",
       independent_all_detected_boxes_count=len(polygons),
       original_OCR_boxes_count=len(existing),
       unmatched_v6_detected_text_regions=new,
       unmatched_regions_are_NOT_price_row_truth=True,
       source_price_line_completeness_NOT_verified=True,
       independent_ocrv6_recognition_of_new_regions_NOT_yet_verified=True)
    out=DET_EVIDENCE/(sha[:24]+"-p"+str(page).zfill(5)+"-det-v16.json.gz")
    temp=out.with_suffix(".tmp")
    with gzip.open(temp,"wt",encoding="utf8") as f:json.dump(proof,f,ensure_ascii=False,separators=(",",":"))
    os.replace(temp,out)
    db.execute("""UPDATE pages SET independent_det_status='DONE_V16',
       independent_region_count=?,independent_unmatched_count=?,
       independent_detection_evidence_file=?,independent_image_origin=?,
       independent_raster_sha=?,independent_checked_at=?,
       independent_attempts=independent_attempts+1,error_message=''
       WHERE page_key=? AND independent_det_status!='DONE_REUSED_V14'""",
       (len(polygons),len(new),str(out),origin,render_sha,utc(),key))
def main():
    arg=argparse.ArgumentParser()
    arg.add_argument("--max-new-pages",type=int,default=14265)
    arg.add_argument("--max-minutes",type=float,default=45.0)
    a=arg.parse_args()
    if not MODEL.joinpath("inference.yml").exists():
        raise RuntimeError("Offline PP-OCRv6_medium_det model unavailable")
    if shutil.disk_usage(str(OUT)).free<8*(1024**3):
        raise RuntimeError("Disk free <8GiB: fail closed before full source render")
    mutex()
    try:
        with closing(sqlite3.connect(DATABASE)) as db:
            sql(db)
            pages=db.execute("""SELECT page_key,source_sha,source_id,page,original_raster,
                          original_raster_sha,original_ocr_json
                 FROM pages WHERE independent_det_status='PENDING'
                 ORDER BY CASE risk WHEN 'P0' THEN 0 WHEN 'P1' THEN 1
                 WHEN 'P2' THEN 2 ELSE 3 END,
                 CASE WHEN original_raster='' THEN 0 ELSE 1 END,
                 source_id,page LIMIT ?""",(a.max_new_pages,)).fetchall()
            print("V16_DETECTOR_UNPROCESSED_SCOPE",len(pages),"MAX_MINUTES",a.max_minutes,flush=True)
            if not pages:return
            model=create_predictor(model_name="PP-OCRv6_medium_det",
                                   model_dir=str(MODEL),device="cpu")
            print("V16_INDEPENDENT_SOURCE_DETECTOR_READY",flush=True)
            counters=Counter();start=time.monotonic()
            for index,item in enumerate(pages,1):
                if time.monotonic()-start>=a.max_minutes*60:break
                key=item[0]
                try:
                    execute(model,db,item)
                    counters["DONE_V16"]+=1
                except Exception as e:
                    error=type(e).__name__+": "+str(e)[:260]
                    db.execute("""UPDATE pages SET
                      independent_det_status='PENDING' ,
                      independent_attempts=independent_attempts+1,
                      error_message=?,independent_checked_at=?
                      WHERE page_key=?""",(error,utc(),key))
                    row=db.execute("SELECT independent_attempts FROM pages WHERE page_key=?",(key,)).fetchone()
                    if row and row[0]>=3:
                        db.execute("UPDATE pages SET independent_det_status='BLOCKED_RETRY_EXHAUSTED' WHERE page_key=?",(key,))
                    counters["failed_or_retry"]+=1
                    print("V16_PAGE_ERROR",key,error,flush=True)
                db.commit()
                if index%25==0:
                    print("V16_SOURCE_PAGE_PROGRESS",index,"/",len(pages),
                          "NEW_DONE",counters["DONE_V16"],
                          "FAILURES",counters["failed_or_retry"],
                          "MINUTES",round((time.monotonic()-start)/60,2),flush=True)
            snapshot=status()
            (OUT/"V16-LIVE-ACCEPTANCE-STATUS.json").write_text(
                json.dumps(snapshot,ensure_ascii=False,indent=2),encoding="utf8")
            print("V16_BATCH_COMPLETE",json.dumps(dict(counters),ensure_ascii=False),
                  "LIVE",json.dumps(snapshot["independent_detector_by_state"]),flush=True)
    finally:unlock()
if __name__=="__main__":main()

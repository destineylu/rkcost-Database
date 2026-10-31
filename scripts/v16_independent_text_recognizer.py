"""V16 source-image independent text recognition of unmatched V6 detected regions.

Safe to resume after shutdown or error. OCR model v6 medium_rec reads cropped
pixels, NEVER trusts prior OCR text as input. 1,501 V14 pages reuse completed
V14 text evidence. Source originals, machine SQLite, V9 and official price DB
are all read-only. Output is machine hypothesis, not source-priced-row truth.
"""
from __future__ import annotations
import argparse,gzip,json,sys,sqlite3,time,os,hashlib
from collections import Counter
from contextlib import closing
from pathlib import Path
import numpy as np
from PIL import Image
from paddlex import create_predictor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.v16_corpus_acceptance import DATABASE,OUT,utc,sql,status,filehash

MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"
LOCK=OUT/"v16-independent-text-rec.lock.json"
import psutil
def lock(lockfile):
    for retry in range(2):
        try:
            with lockfile.open("x",encoding="utf8") as f:
                json.dump({"pid":os.getpid(),"created":utc()},f)
            return
        except FileExistsError:
            try:prior=json.loads(lockfile.read_text("utf8"))
            except Exception:raise RuntimeError("V16 text recognition lock unreadable")
            if psutil.pid_exists(int(prior.get("pid") or 0)):
                raise RuntimeError("V16 independent recognition already in progress")
            lockfile.unlink()
def unlock(lockfile):
    if lockfile.exists():
        try:
            if json.loads(lockfile.read_text("utf8")).get("pid")==os.getpid():lockfile.unlink()
        except Exception:pass
def label(text,score):
    import re
    if score<.82:return "LOW_CONFIDENCE_TEXT"
    if re.fullmatch(r"(?:工程量|数量|Qty\.?|Quantity|单价|综合单价|Unit\s*Price|Rate|合价|金额|Amount|Total\s*Amount)",text,re.I):
        return "BOQ_COLUMN_HEADER_PROPOSAL"
    if re.fullmatch(r"\s*\d{10,12}\s*",text):
        return "BOQ_CODE_PROPOSAL"
    if re.fullmatch(r"\s*(?:[￥¥$]\s*)?[\d,]+(?:\.\d{1,4})?\s*",text):
        return "NUMERIC_FIELD_PROPOSAL"
    return "GENERAL_TEXT_OR_DESCRIPTION"
def load_proof(path):
    with gzip.open(path,"rt",encoding="utf8") as f:return json.load(f)
def predict(model,image,bb):
    x0,y0,x1,y1=map(float,bb)
    a=max(0,int(x0)-5);b=max(0,int(y0)-5)
    c=min(image.width,int(x1)+6);d=min(image.height,int(y1)+6)
    if c<=a or d<=b:raise ValueError("Invalid V6 text region geometry")
    cr=image.crop((a,b,c,d)).convert("RGB")
    cr=cr.resize((max(20,cr.width*3),max(20,cr.height*3)),Image.Resampling.LANCZOS)
    result=list(model.predict(input=np.array(cr)))
    if len(result)!=1:raise ValueError("V6 text recognizer returned invalid result count")
    obj=result[0].json.get("res",result[0].json)
    return str(obj.get("rec_text","")).strip(),float(obj.get("rec_score") or 0.)
def run():
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-pages",type=int,default=14265)
    ap.add_argument("--max-minutes",type=float,default=42.)
    ap.add_argument("--device",choices=["cpu","gpu:0"],default="cpu")
    ap.add_argument("--database",default=str(DATABASE),
                    help="Optional isolated SQLite clone for GPU parity tests; normally V16 ledger.")
    options=ap.parse_args()
    if options.device=="gpu:0":
        import paddle
        if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count()<1:
            raise RuntimeError("Paddle GPU device is unavailable; refusing CPU fallback")
        paddle.set_device("gpu:0")
    if not MODEL.joinpath("inference.yml").exists():raise RuntimeError("V16 independent recognizer weights missing")
    lockfile=(LOCK if Path(options.database).resolve()==DATABASE.resolve()
             else Path(options.database).with_suffix(".v16-rec.lock.json"))
    lock(lockfile)
    try:
        with closing(sqlite3.connect(options.database)) as db:
            sql(db)
            toread=db.execute("""SELECT page_key,source_sha,source_id,page,risk,
                    independent_unmatched_count,independent_detection_evidence_file,
                    independent_raster_sha
                  FROM pages
                  WHERE independent_det_status='DONE_V16'
                  AND independent_rec_status='PENDING'
                  ORDER BY CASE risk WHEN 'P0' THEN 0 WHEN 'P1' THEN 1
                    WHEN 'P2' THEN 2 ELSE 3 END,source_id,page LIMIT ?""",
                    (options.max_pages,)).fetchall()
            print("V16_SECOND_TEXT_IMAGE_PAGE_QUEUE",len(toread),flush=True)
            if not toread:return
            model=create_predictor(model_name="PP-OCRv6_medium_rec",
                                   model_dir=str(MODEL),device=options.device)
            print("V16_RECOGNIZER_EXECUTION_DEVICE",options.device,flush=True)
            start=time.monotonic();ctr=Counter()
            print("V16_SOURCE_IMAGE_TEXT_RECOGNIZER_INITIALIZED",flush=True)
            for i,(pagekey,sha,sid,page,tier,expected,proof_path,imgsha) in enumerate(toread,1):
                if time.monotonic()-start>options.max_minutes*60:break
                try:
                    proof=load_proof(proof_path)
                    if proof["source_sha256"]!=sha or proof["page"]!=page:
                        raise ValueError("Recognized page source SHA mismatch")
                    if len(proof["unmatched_v6_detected_text_regions"])!=expected:
                        raise ValueError("Missing independent detected boxes")
                    img=Path(proof["rendered_raster_path"])
                    if filehash(img)!=imgsha:
                        raise ValueError("Original page JPEG SHA changed before OCR")
                    prior={r[0] for r in db.execute(
                        "SELECT region_index FROM independent_recognized_regions WHERE page_key=?",(pagekey,))}
                    with Image.open(img) as native:
                        source=native.convert("RGB")
                        for j,box in enumerate(proof["unmatched_v6_detected_text_regions"]):
                            if j in prior:continue
                            text,score=predict(model,source,box["bbox"])
                            db.execute("""INSERT OR IGNORE INTO independent_recognized_regions
                                 VALUES(?,?,?,?,?,?,?,?,?,?)""",
                                (pagekey,j,sha,json.dumps(box["bbox"]),box["score"],text,
                                 score,label(text,score),imgsha,utc()))
                            # Every 10 boxes checkpoint to prevent long-page loss.
                            if (j+1)%10==0:db.commit()
                    current=db.execute(
                        "SELECT count(*) FROM independent_recognized_regions WHERE page_key=?",(pagekey,)).fetchone()[0]
                    if current!=expected:raise ValueError("Page OCR boxes not exhaustively checkpointed")
                    db.execute("""UPDATE pages SET independent_rec_status='DONE_V16',
                        independent_recognized_count=?,independent_rec_checked_at=?,
                        error_message='' WHERE page_key=?""",(current,utc(),pagekey))
                    ctr["done"]+=1
                    ctr["regions_recognized"]+=current
                except Exception as err:
                    # GPU runtime failure must not turn a source page into a
                    # human-reviewed block, or silently skip its OCR fields.
                    # Release the lock and fail the GPU runner so the V16
                    # controller can retry the exact page on its frozen CPU path.
                    if options.device=="gpu:0":
                        db.execute("""UPDATE pages SET independent_rec_status='PENDING',
                          independent_rec_checked_at=?,error_message=?
                          WHERE page_key=?""",(utc(),"GPU_FALLBACK_REQUIRED "+
                                       type(err).__name__+": "+str(err)[:210],pagekey))
                        db.commit()
                        print("V16_GPU_SOURCE_PAGE_CPU_FALLBACK_REQUIRED",sid,page,
                              type(err).__name__,str(err)[:110],flush=True)
                        raise RuntimeError("GPU recognition failed; CPU fallback needed") from err
                    db.execute("""UPDATE pages SET independent_rec_status='BLOCKED_TEXT_RECHECK',
                         independent_rec_checked_at=?,error_message=?
                         WHERE page_key=?""",(utc(),type(err).__name__+": "+str(err)[:250],pagekey))
                    ctr["failed"]+=1
                    print("V16_OCR_PAGE_BLOCKED",sid,page,type(err).__name__,str(err)[:90],flush=True)
                db.commit()
                if i%20==0:
                    print("V16_INDEPENDENT_TEXT_PAGE_PROGRESS",i,"/",len(toread),
                          "NEW_DONE",ctr["done"],"FAILED",ctr["failed"],
                          "SECONDS",round(time.monotonic()-start,1),flush=True)
            print("RESULT",json.dumps(dict(ctr),ensure_ascii=False),
                  "CURRENT",json.dumps(status()["independent_text_readback_by_state"]),flush=True)
    finally:unlock(lockfile)
if __name__=="__main__":run()

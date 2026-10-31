"""Independent PP-OCRv6 GPU crop readback for the 2,104 V16 numeric row candidates.

Every crop is checkpointed in an isolated triage SQLite database. The original
PDFs, frozen OCR, V16 source ledger, V9 review queue and official Registry are
read-only. This is an OCR comparison, not source-price approval.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,sqlite3,time,os
from collections import defaultdict,Counter
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
import psutil
import numpy as np
from PIL import Image
from paddlex import create_predictor
import paddle

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
OUT=BASE/"v16-full-source-acceptance"
TRIAGE=OUT/"v16-row-candidate-triage"
CANDIDATES=TRIAGE/"V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv"
V16_DB=OUT/"v16-all-1349-source-ledger.sqlite3"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"
DB=TRIAGE/"V16-NUMERIC-CROP-OCR-CHECKPOINT.sqlite3"
REPORT=TRIAGE/"V16-2104-NUMERIC-CROP-INDEPENDENT-OCR.csv"
SUMMARY=TRIAGE/"V16-NUMERIC-CROP-OCR-SUMMARY.json"
LOCK=TRIAGE/"V16-NUMERIC-CROP-OCR.lock.json"

def utc():return datetime.now(timezone.utc).isoformat()
def sha_file(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()
def dec(x):
    try:
        if x is None:return None
        s=str(x).strip().replace(",","").replace("￥","").replace("¥","").replace("$","").replace(" ","")
        if not s:return None
        z=Decimal(s)
        return z if z.is_finite() else None
    except (InvalidOperation,ValueError):return None
def crop_key(sha,page,role,box):
    payload=json.dumps([sha,int(page),role,[round(float(x),2) for x in box]],separators=(",",":"))
    return hashlib.sha256(payload.encode("utf8")).hexdigest()
def setup(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    db.execute("""CREATE TABLE IF NOT EXISTS crops(
      crop_key TEXT PRIMARY KEY,source_sha TEXT NOT NULL,source_id TEXT NOT NULL,
      page INTEGER NOT NULL,role TEXT NOT NULL,bbox_json TEXT NOT NULL,
      raster_path TEXT NOT NULL,raster_sha_expected TEXT NOT NULL,
      source_text TEXT NOT NULL,gpu_text TEXT NOT NULL DEFAULT '',
      gpu_score REAL NOT NULL DEFAULT 0,status TEXT NOT NULL DEFAULT 'PENDING',
      error TEXT NOT NULL DEFAULT '',checked_utc TEXT NOT NULL DEFAULT '')""")
    db.execute("""CREATE TABLE IF NOT EXISTS candidate_cells(
      candidate_id TEXT NOT NULL,role TEXT NOT NULL,crop_key TEXT NOT NULL,
      PRIMARY KEY(candidate_id,role))""")
    db.commit()
def make_predictor():
    if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count()<1:
        raise RuntimeError("GPU unavailable; refusing CPU fallback for independent crop test")
    paddle.set_device("gpu:0")
    assert paddle.to_tensor([[1.0,2.0],[3.0,4.0]]).numpy().shape==(2,2)
    return create_predictor(model_name="PP-OCRv6_medium_rec",
                            model_dir=str(MODEL),device="gpu:0")
def recognize(model,image,box):
    x0,y0,x1,y1=map(float,box)
    l=max(0,int(x0)-5);t=max(0,int(y0)-5)
    r=min(image.width,int(x1)+6);b=min(image.height,int(y1)+6)
    if r<=l or b<=t:raise ValueError("invalid crop bounds")
    cr=image.crop((l,t,r,b)).convert("RGB")
    cr=cr.resize((max(20,cr.width*3),max(20,cr.height*3)),Image.Resampling.LANCZOS)
    result=list(model.predict(input=np.array(cr)))
    if len(result)!=1:raise ValueError("unexpected crop OCR result count")
    obj=result[0].json.get("res",result[0].json)
    return str(obj.get("rec_text","")).strip(),float(obj.get("rec_score") or 0.)

def _run():
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-crops",type=int,default=0,help="0 means all remaining unique numeric crops")
    ap.add_argument("--max-minutes",type=float,default=35.)
    ap.add_argument("--skip-raster-sha",action="store_true",help="diagnostic only; do not use for final full run")
    args=ap.parse_args()
    if not CANDIDATES.is_file():raise FileNotFoundError(CANDIDATES)
    with CANDIDATES.open("r",encoding="utf-8-sig",newline="") as f:candidates=list(csv.DictReader(f))
    jobs={}
    with closing(sqlite3.connect(DB)) as db:
        setup(db)
        for c in candidates:
            try:boxes=json.loads(c["numeric_box_json"])
            except Exception:continue
            for role in ("quantity","unit_price","amount"):
                box=boxes.get(role)
                if not isinstance(box,list) or len(box)!=4:continue
                ck=crop_key(c["source_sha256"],int(c["page"]),role,box)
                db.execute("""INSERT OR IGNORE INTO crops
                    (crop_key,source_sha,source_id,page,role,bbox_json,raster_path,
                     raster_sha_expected,source_text)
                    VALUES(?,?,?,?,?,?,?,?,?)""",
                    (ck,c["source_sha256"],c["source_id"],int(c["page"]),role,
                     json.dumps(box),c["source_raster_path"],c["independent_raster_sha"],
                     str(c.get(role,""))))
                db.execute("INSERT OR IGNORE INTO candidate_cells VALUES(?,?,?)",
                           (c["candidate_id"],role,ck))
        db.commit()
        total=db.execute("SELECT count(*) FROM crops").fetchone()[0]
        done=db.execute("SELECT count(*) FROM crops WHERE status='DONE'").fetchone()[0]
        todo=db.execute("SELECT count(*) FROM crops WHERE status='PENDING'").fetchone()[0]
        print("GPU_NUMERIC_CROP_QUEUE",json.dumps(dict(candidates=len(candidates),unique_crops=total,
             already_done=done,pending=todo),ensure_ascii=True),flush=True)
        if todo==0:
            export(db,candidates)
            return
        model=make_predictor()
        print("NUMERIC_CROP_GPU_READY",paddle.__version__,
              "CUDA",paddle.version.cuda(),"DEVICE","gpu:0",flush=True)
        start=time.monotonic();processed=0;errors=Counter()
        # Group by source raster so every PDF page is opened and hash-checked once.
        remaining=db.execute("""SELECT crop_key,source_sha,source_id,page,role,bbox_json,
             raster_path,raster_sha_expected,source_text FROM crops
             WHERE status='PENDING' ORDER BY raster_path,page,role,crop_key""").fetchall()
        grouped=defaultdict(list)
        for row in remaining:grouped[(row[6],row[7])].append(row)
        for (raster_path,expected_sha),rows in grouped.items():
            if args.max_crops and processed>=args.max_crops:break
            if time.monotonic()-start>=args.max_minutes*60:break
            if not raster_path or not Path(raster_path).is_file():
                err="SOURCE_RASTER_MISSING"
                db.executemany("UPDATE crops SET status='BLOCKED',error=?,checked_utc=? WHERE crop_key=?",
                               [(err,utc(),x[0]) for x in rows])
                db.commit();errors[err]+=len(rows);continue
            try:
                if not args.skip_raster_sha and expected_sha and sha_file(raster_path)!=expected_sha:
                    raise ValueError("SOURCE_RASTER_SHA256_MISMATCH")
                with Image.open(raster_path) as im:
                    image=im.convert("RGB")
                    for row in rows:
                        if args.max_crops and processed>=args.max_crops:break
                        if time.monotonic()-start>=args.max_minutes*60:break
                        ck,source_sha,sid,page,role,bbox_json,_,_,source_text=row
                        try:
                            text,score=recognize(model,image,json.loads(bbox_json))
                            db.execute("""UPDATE crops SET gpu_text=?,gpu_score=?,status='DONE',
                                checked_utc=?,error='' WHERE crop_key=?""",
                                (text,score,utc(),ck))
                            processed+=1
                        except Exception as e:
                            # A bad individual crop is evidence to inspect; retain
                            # it as blocked rather than fabricate a text value.
                            err=type(e).__name__+":"+str(e)[:180]
                            db.execute("""UPDATE crops SET status='BLOCKED',error=?,checked_utc=?
                                WHERE crop_key=?""",(err,utc(),ck))
                            errors[type(e).__name__]+=1
                        if processed%50==0:
                            db.commit()
                            print("GPU_NUMERIC_CROP_PROGRESS",processed,"/",min(todo,args.max_crops or todo),
                                  "TOTAL_DONE",db.execute("SELECT count(*) FROM crops WHERE status='DONE'").fetchone()[0],
                                  "ERRORS",dict(errors),"SECONDS",round(time.monotonic()-start,1),flush=True)
                db.commit()
            except Exception as e:
                err=type(e).__name__+":"+str(e)[:180]
                db.executemany("UPDATE crops SET status='BLOCKED',error=?,checked_utc=? WHERE crop_key=?",
                               [(err,utc(),x[0]) for x in rows])
                db.commit();errors[type(e).__name__]+=len(rows)
                print("GPU_NUMERIC_PAGE_BLOCKED",rows[0][2],rows[0][3],err,flush=True)
        print("GPU_NUMERIC_CROP_BATCH_FINISHED",json.dumps(dict(processed=processed,
              errors=dict(errors),seconds=round(time.monotonic()-start,1)),ensure_ascii=True),flush=True)
        export(db,candidates)

def export(db,candidates):
    byid=defaultdict(dict)
    for cid,role,text,score,status,error,source_text in db.execute("""
      SELECT cc.candidate_id,cc.role,c.gpu_text,c.gpu_score,c.status,c.error,c.source_text
      FROM candidate_cells cc JOIN crops c ON c.crop_key=cc.crop_key"""):
        byid[cid][role]=dict(text=text,score=score,status=status,error=error,source_text=source_text)
    out=[]
    for c in candidates:
        cells=byid.get(c["candidate_id"],{})
        original={k:dec(c.get(k)) for k in ("quantity","unit_price","printed_amount")}
        read={k:dec(cells.get(k,{}).get("text")) for k in ("quantity","unit_price","amount")}
        field_agree={}
        for role,key in (("quantity","quantity"),("unit_price","unit_price"),("amount","printed_amount")):
            field_agree[role]=(original[key] is not None and read[role] is not None and original[key]==read[role])
        parsed=all(read.get(k) is not None for k in ("quantity","unit_price","amount"))
        diff=abs(read["quantity"]*read["unit_price"]-read["amount"]) if parsed else None
        q=read.get("quantity")
        tol=max(Decimal(".015"),abs(q)*Decimal(".005")+Decimal(".01")) if q is not None else None
        arith="GPU_CROP_TRIPLE_ARITHMETIC_PASS" if diff is not None and tol is not None and diff<=tol else (
            "GPU_CROP_TRIPLE_ARITHMETIC_FAIL" if diff is not None else "GPU_CROP_NUMERIC_PARSE_INCOMPLETE")
        n_done=sum(cells.get(k,{}).get("status")=="DONE" for k in ("quantity","unit_price","amount"))
        scores=[cells.get(k,{}).get("score",0) for k in ("quantity","unit_price","amount") if cells.get(k,{}).get("status")=="DONE"]
        out.append(dict(candidate_id=c["candidate_id"],source_id=c["source_id"],page=c["page"],
            row_y=c["row_y"],item_hint=c["item_hint"],original_quantity=c["quantity"],
            original_unit_price=c["unit_price"],original_amount=c["printed_amount"],
            gpu_quantity_text=cells.get("quantity",{}).get("text",""),
            gpu_quantity_score=cells.get("quantity",{}).get("score",""),
            gpu_unit_price_text=cells.get("unit_price",{}).get("text",""),
            gpu_unit_price_score=cells.get("unit_price",{}).get("score",""),
            gpu_amount_text=cells.get("amount",{}).get("text",""),
            gpu_amount_score=cells.get("amount",{}).get("score",""),
            quantity_agrees=field_agree["quantity"],unit_price_agrees=field_agree["unit_price"],
            amount_agrees=field_agree["amount"],
            all_three_fields_agree=all(field_agree.values()),
            gpu_fields_done=n_done,gpu_numeric_parse_complete=parsed,
            gpu_arithmetic_check=arith,gpu_computed_amount=str(read["quantity"]*read["unit_price"]) if parsed else "",
            gpu_amount_difference=str(diff) if diff is not None else "",
            gpu_rounding_tolerance=str(tol) if tol is not None else "",
            gpu_min_confidence=min(scores) if scores else "",
            crop_statuses=";".join(cells.get(k,{}).get("status","PENDING") for k in ("quantity","unit_price","amount")),
            crop_errors=";".join(cells.get(k,{}).get("error","") for k in ("quantity","unit_price","amount")),
            original_match_category=c["match_category"],original_priority=c["priority"],
            source_raster_path=c["source_raster_path"],source_pdf_path=c["source_pdf_path"],
            candidate_evidence_gzip=c["candidate_evidence_gzip"],
            source_visual_verified=False,source_price_truth_verified=False))
    path=REPORT
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(out[0].keys()) if out else ["candidate_id"])
        w.writeheader();w.writerows(out)
    statuses=Counter()
    for row in out:
        if row["crop_statuses"]=="DONE;DONE;DONE":
            statuses["THREE_CROPS_DONE"]+=1
            if row["all_three_fields_agree"]:statuses["THREE_CROPS_EXACT_MATCH"]+=1
            else:statuses["THREE_CROPS_HAS_DISAGREEMENT"]+=1
            statuses[row["gpu_arithmetic_check"]]+=1
        else:statuses["INCOMPLETE_OR_BLOCKED"]+=1
    with closing(sqlite3.connect(DB)) as cdb:
        statuses_db=dict(cdb.execute("SELECT status,count(*) FROM crops GROUP BY status").fetchall())
        total_crops=cdb.execute("SELECT count(*) FROM crops").fetchone()[0]
    summary=dict(as_of=utc(),candidate_rows=len(out),unique_numeric_crops=total_crops,
        crop_statuses=statuses_db,candidate_summary=dict(statuses),
        gpu_device="gpu:0",model="PP-OCRv6_medium_rec",
        all_three_numeric_cells_independently_reread=sum(r["crop_statuses"]=="DONE;DONE;DONE" for r in out),
        candidates_with_any_numeric_disagreement=sum(r["crop_statuses"]=="DONE;DONE;DONE" and not r["all_three_fields_agree"] for r in out),
        candidates_with_GPU_crop_arithmetic_fail=sum(r["gpu_arithmetic_check"]=="GPU_CROP_TRIPLE_ARITHMETIC_FAIL" for r in out),
        source_visual_verified=0,source_price_truth_verified=0,
        official_price_publications=0,source_row_recall_still_unproven=True,
        outputs=dict(csv=str(path),checkpoint=str(DB)),
        interpretation="Independent OCR on numeric source-image crops only. Matching text does not establish correct source column, unit, row inclusion or contractual approval.")
    SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print("GPU_NUMERIC_CROP_SUMMARY",json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

def acquire_lock():
    for _ in range(2):
        try:
            with LOCK.open("x",encoding="utf8") as f:
                json.dump({"pid":os.getpid(),"created_utc":utc()},f)
            return
        except FileExistsError:
            try:
                prior=json.loads(LOCK.read_text("utf8"))
                pid=int(prior.get("pid") or 0)
            except Exception as e:
                raise RuntimeError("Numeric crop OCR lock unreadable; refusing concurrent write") from e
            if psutil.pid_exists(pid):
                try:
                    cmd=" ".join(psutil.Process(pid).cmdline()).casefold()
                except Exception:cmd=""
                if "v16_candidate_numeric_crop_ocr.py" in cmd and str(ROOT).casefold() in cmd:
                    raise RuntimeError("Numeric crop OCR is already running under PID "+str(pid))
            LOCK.unlink(missing_ok=True)
    raise RuntimeError("Unable to acquire numeric crop OCR lock")

def release_lock():
    try:
        if int(json.loads(LOCK.read_text("utf8")).get("pid") or 0)==os.getpid():
            LOCK.unlink(missing_ok=True)
    except Exception:pass

def main():
    acquire_lock()
    try:
        _run()
    finally:
        release_lock()

if __name__=="__main__":main()

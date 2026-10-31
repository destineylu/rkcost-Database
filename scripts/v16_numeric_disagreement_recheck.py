"""Multi-preprocessing GPU OCR recheck for numeric-crop disagreements/low confidence.

Only rechecks candidates whose crop OCR disagreed, failed arithmetic, or had a
low confidence (<0.90). Each variant result is checkpointed. Source PDFs and
all production/review databases remain read-only.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,sqlite3,time,os
from collections import defaultdict,Counter
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
import psutil,numpy as np
from PIL import Image,ImageOps,ImageEnhance
from paddlex import create_predictor
import paddle

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
TRIAGE=BASE/"v16-full-source-acceptance/v16-row-candidate-triage"
CAND=TRIAGE/"V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv"
BASELINE=TRIAGE/"V16-2104-NUMERIC-CROP-INDEPENDENT-OCR.csv"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"
DB=TRIAGE/"V16-NUMERIC-CROP-VARIANT-RECHECK.sqlite3"
OUT=TRIAGE/"V16-NUMERIC-CROP-VARIANT-RECHECK.csv"
SUMMARY=TRIAGE/"V16-NUMERIC-CROP-VARIANT-RECHECK-SUMMARY.json"
LOCK=TRIAGE/"V16-NUMERIC-CROP-VARIANT-RECHECK.lock.json"
VARIANTS=("tight4x","wide3x","autocontrast4x")

def utc():return datetime.now(timezone.utc).isoformat()
def dec(x):
    try:
        if x is None:return None
        s=str(x).strip().replace(",","").replace("￥","").replace("¥","").replace("$","").replace(" ","")
        if not s:return None
        z=Decimal(s)
        return z if z.is_finite() else None
    except (InvalidOperation,ValueError):return None
def sha_file(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()
def setup(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    db.execute("""CREATE TABLE IF NOT EXISTS variants(
      candidate_id TEXT NOT NULL,role TEXT NOT NULL,variant TEXT NOT NULL,
      source_text TEXT NOT NULL,gpu_text TEXT NOT NULL DEFAULT '',gpu_score REAL NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'PENDING',error TEXT NOT NULL DEFAULT '',
      checked_utc TEXT NOT NULL DEFAULT '',PRIMARY KEY(candidate_id,role,variant))""")
    db.commit()
def acquire_lock():
    for _ in range(2):
        try:
            with LOCK.open("x",encoding="utf8") as f:json.dump({"pid":os.getpid(),"created_utc":utc()},f)
            return
        except FileExistsError:
            try:pid=int(json.loads(LOCK.read_text("utf8")).get("pid") or 0)
            except Exception as e:raise RuntimeError("Variant recheck lock unreadable; refusing concurrent write") from e
            if psutil.pid_exists(pid):
                try:cmd=" ".join(psutil.Process(pid).cmdline()).casefold()
                except Exception:cmd=""
                if "v16_numeric_disagreement_recheck.py" in cmd and str(ROOT).casefold() in cmd:
                    raise RuntimeError("Variant OCR already running under PID "+str(pid))
            LOCK.unlink(missing_ok=True)
    raise RuntimeError("Unable to acquire variant recheck lock")
def release_lock():
    try:
        if int(json.loads(LOCK.read_text("utf8")).get("pid") or 0)==os.getpid():LOCK.unlink(missing_ok=True)
    except Exception:pass
def make_predictor():
    if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count()<1:
        raise RuntimeError("GPU unavailable; this independent variant check does not silently switch to CPU")
    paddle.set_device("gpu:0")
    return create_predictor(model_name="PP-OCRv6_medium_rec",model_dir=str(MODEL),device="gpu:0")
def recognize(model,image,box,variant):
    x0,y0,x1,y1=map(float,box)
    pad,scale=(2,4) if variant=="tight4x" else ((8,3) if variant=="wide3x" else (5,4))
    l=max(0,int(x0)-pad);t=max(0,int(y0)-pad)
    r=min(image.width,int(x1)+pad+1);b=min(image.height,int(y1)+pad+1)
    if r<=l or b<=t:raise ValueError("invalid numeric crop")
    cr=image.crop((l,t,r,b)).convert("RGB")
    if variant=="autocontrast4x":
        cr=ImageOps.autocontrast(cr.convert("L")).convert("RGB")
        cr=ImageEnhance.Contrast(cr).enhance(1.15)
    cr=cr.resize((max(20,cr.width*scale),max(20,cr.height*scale)),Image.Resampling.LANCZOS)
    result=list(model.predict(input=np.array(cr)))
    if len(result)!=1:raise ValueError("invalid OCR output count")
    obj=result[0].json.get("res",result[0].json)
    return str(obj.get("rec_text","")).strip(),float(obj.get("rec_score") or 0.)
def consensus(values):
    parsed=[dec(x) for x in values]
    good=[x for x in parsed if x is not None]
    if not good:return None,0
    counts=Counter(good)
    val,n=counts.most_common(1)[0]
    return (val,n) if n>=2 else (None,n)
def _run():
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-minutes",type=float,default=8.)
    ap.add_argument("--max-rows",type=int,default=0)
    args=ap.parse_args()
    with CAND.open("r",encoding="utf-8-sig",newline="") as f:candidates={r["candidate_id"]:r for r in csv.DictReader(f)}
    with BASELINE.open("r",encoding="utf-8-sig",newline="") as f:baseline={r["candidate_id"]:r for r in csv.DictReader(f)}
    selected=[]
    for cid,c in candidates.items():
        b=baseline.get(cid,{})
        try:low=float(b.get("gpu_min_confidence") or 0)<.90
        except Exception:low=True
        if (b.get("all_three_fields_agree")!="True" or
            b.get("gpu_arithmetic_check")!="GPU_CROP_TRIPLE_ARITHMETIC_PASS" or low):
            selected.append(cid)
    if args.max_rows:selected=selected[:args.max_rows]
    with closing(sqlite3.connect(DB)) as db:
        setup(db)
        for cid in selected:
            c=candidates[cid];b=baseline.get(cid,{})
            boxes=json.loads(c["numeric_box_json"])
            for role,source_text in (("quantity",c["quantity"]),("unit_price",c["unit_price"]),("amount",c["printed_amount"])):
                for variant in VARIANTS:
                    db.execute("""INSERT OR IGNORE INTO variants(candidate_id,role,variant,source_text)
                                  VALUES(?,?,?,?)""",(cid,role,variant,source_text))
        db.commit()
        pending=db.execute("SELECT count(*) FROM variants WHERE status='PENDING'").fetchone()[0]
        done=db.execute("SELECT count(*) FROM variants WHERE status='DONE'").fetchone()[0]
        print("VARIANT_RECHECK_QUEUE",json.dumps(dict(selected_candidates=len(selected),already_done=done,pending=pending),ensure_ascii=True),flush=True)
        if pending==0:
            export(db,selected,candidates,baseline);return
        model=make_predictor()
        print("VARIANT_GPU_READY",paddle.__version__,paddle.version.cuda(),flush=True)
        start=time.monotonic();processed=0;errors=Counter()
        tasks=db.execute("""SELECT v.candidate_id,v.role,v.variant,c.source_text
          FROM variants v JOIN (SELECT candidate_id,role,source_text FROM variants GROUP BY candidate_id,role,source_text) c
          ON c.candidate_id=v.candidate_id AND c.role=v.role
          WHERE v.status='PENDING' ORDER BY v.candidate_id,v.role,v.variant""").fetchall()
        grouped=defaultdict(list)
        for cid,role,variant,source_text in tasks:
            c=candidates[cid];boxes=json.loads(c["numeric_box_json"])
            grouped[(c["source_raster_path"],c["independent_raster_sha256"] if "independent_raster_sha256" in c else c["independent_raster_sha"])].append((cid,role,variant,source_text,boxes.get(role)))
        for (raster,expected_sha),items in grouped.items():
            if time.monotonic()-start>=args.max_minutes*60:break
            if not raster or not Path(raster).is_file():
                err="SOURCE_RASTER_MISSING"
                db.executemany("UPDATE variants SET status='BLOCKED',error=?,checked_utc=? WHERE candidate_id=? AND role=? AND variant=?",
                    [(err,utc(),x[0],x[1],x[2]) for x in items]);db.commit();errors[err]+=len(items);continue
            try:
                if expected_sha and sha_file(raster)!=expected_sha:raise ValueError("SOURCE_RASTER_SHA256_MISMATCH")
                with Image.open(raster) as im:
                    image=im.convert("RGB")
                    for cid,role,variant,source_text,box in items:
                        if time.monotonic()-start>=args.max_minutes*60:break
                        try:
                            text,score=recognize(model,image,box,variant)
                            db.execute("""UPDATE variants SET gpu_text=?,gpu_score=?,status='DONE',
                               checked_utc=?,error='' WHERE candidate_id=? AND role=? AND variant=?""",
                               (text,score,utc(),cid,role,variant))
                            processed+=1
                        except Exception as e:
                            err=type(e).__name__+":"+str(e)[:160]
                            db.execute("""UPDATE variants SET status='BLOCKED',error=?,checked_utc=?
                              WHERE candidate_id=? AND role=? AND variant=?""",(err,utc(),cid,role,variant))
                            errors[type(e).__name__]+=1
                        if processed%30==0:
                            db.commit();print("VARIANT_PROGRESS",processed,"PENDING",db.execute("select count(*) from variants where status='PENDING'").fetchone()[0],"ERRORS",dict(errors),flush=True)
                db.commit()
            except Exception as e:
                err=type(e).__name__+":"+str(e)[:160]
                db.executemany("UPDATE variants SET status='BLOCKED',error=?,checked_utc=? WHERE candidate_id=? AND role=? AND variant=?",
                    [(err,utc(),x[0],x[1],x[2]) for x in items]);db.commit();errors[type(e).__name__]+=len(items)
        print("VARIANT_BATCH_DONE",json.dumps(dict(processed=processed,errors=dict(errors),seconds=round(time.monotonic()-start,1)),ensure_ascii=True),flush=True)
        export(db,selected,candidates,baseline)
def export(db,selected,candidates,baseline):
    vals=defaultdict(dict)
    for cid,role,var,text,score,status,error in db.execute("SELECT candidate_id,role,variant,gpu_text,gpu_score,status,error FROM variants"):
        vals[cid].setdefault(role,{})[var]=dict(text=text,score=score,status=status,error=error)
    rows=[]
    for cid in selected:
        c=candidates[cid];b=baseline.get(cid,{})
        r=dict(candidate_id=cid,source_id=c["source_id"],page=c["page"],row_y=c["row_y"],item_hint=c["item_hint"],
          original_quantity=c["quantity"],original_unit_price=c["unit_price"],original_amount=c["printed_amount"],
          baseline_gpu_quantity=b.get("gpu_quantity_text",""),baseline_gpu_unit_price=b.get("gpu_unit_price_text",""),
          baseline_gpu_amount=b.get("gpu_amount_text",""),match_category=c["match_category"],priority=c["priority"])
        field_consensus={};all_done=True
        for role,original,baseline_text in (("quantity",c["quantity"],b.get("gpu_quantity_text","")),
                ("unit_price",c["unit_price"],b.get("gpu_unit_price_text","")),
                ("amount",c["printed_amount"],b.get("gpu_amount_text",""))):
            variant_map=vals.get(cid,{}).get(role,{})
            texts=[variant_map.get(v,{}).get("text","") for v in VARIANTS]
            scores=[variant_map.get(v,{}).get("score",0) for v in VARIANTS if variant_map.get(v,{}).get("status")=="DONE"]
            statuses=[variant_map.get(v,{}).get("status","PENDING") for v in VARIANTS]
            cons,n=consensus(texts)
            field_consensus[role]=cons
            if not all(s=="DONE" for s in statuses):all_done=False
            prefix={"quantity":"q","unit_price":"p","amount":"a"}[role]
            r[prefix+"_variant_texts"]=" | ".join(texts)
            r[prefix+"_variant_scores"]=" | ".join(str(x) for x in scores)
            r[prefix+"_consensus_value"]=str(cons) if cons is not None else ""
            r[prefix+"_consensus_count"]=n
            r[prefix+"_consensus_matches_original"]=(cons is not None and cons==dec(original))
            r[prefix+"_consensus_matches_baseline"]=(cons is not None and cons==dec(baseline_text))
            r[prefix+"_variants_done"]=sum(s=="DONE" for s in statuses)
            r[prefix+"_best_variant_confidence"]=max(scores) if scores else ""
        q,p,a=field_consensus["quantity"],field_consensus["unit_price"],field_consensus["amount"]
        if q is not None and p is not None and a is not None:
            delta=abs(q*p-a);tol=max(Decimal(".015"),abs(q)*Decimal(".005")+Decimal(".01"))
            arith="VARIANT_CONSENSUS_ARITHMETIC_PASS" if delta<=tol else "VARIANT_CONSENSUS_ARITHMETIC_FAIL"
        else:delta=tol=None;arith="VARIANT_CONSENSUS_INCOMPLETE"
        if all_done and all(v is not None for v in field_consensus.values()):
            if all(field_consensus[k]==dec(c[v]) for k,v in (("quantity","quantity"),("unit_price","unit_price"),("amount","printed_amount"))):
                status="VARIANT_CONSENSUS_SUPPORTS_ORIGINAL_CANDIDATE"
            elif all(field_consensus[k]==dec(b[v]) for k,v in (("quantity","gpu_quantity_text"),("unit_price","gpu_unit_price_text"),("amount","gpu_amount_text"))):
                status="VARIANT_CONSENSUS_SUPPORTS_BASELINE_GPU_OCR"
            else:status="VARIANT_CONSENSUS_DISAGREES_WITH_BOTH_ORIGINAL_AND_BASELINE"
        else:status="NO_COMPLETE_VARIANT_CONSENSUS"
        r.update(variant_arithmetic_check=arith,variant_computed_amount=str(q*p) if q is not None and p is not None else "",
                 variant_amount_difference=str(delta) if delta is not None else "",
                 variant_rounding_tolerance=str(tol) if tol is not None else "",
                 variant_recheck_status=status,source_visual_verified=False,source_price_truth_verified=False)
        rows.append(r)
    with OUT.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0].keys()) if rows else ["candidate_id"]);w.writeheader();w.writerows(rows)
    counts=Counter(r["variant_recheck_status"] for r in rows);ar=Counter(r["variant_arithmetic_check"] for r in rows)
    summary=dict(as_of=utc(),candidates_selected=len(rows),variant_predictions_per_candidate_field=len(VARIANTS),
       variant_results=dict(db.execute("SELECT status,count(*) FROM variants GROUP BY status").fetchall()),
       recheck_categories=dict(counts),variant_arithmetic=dict(ar),
       source_visual_verified=0,source_price_truth_verified=0,formal_price_publications=0,
       output=str(OUT),interpretation="Preprocessing-variant OCR consensus is not visual/source truth and does not approve or publish a price.")
    SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print("VARIANT_RECHECK_SUMMARY",json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
def main():
    acquire_lock()
    try:_run()
    finally:release_lock()
if __name__=="__main__":main()

"""V14 standalone SECOND layout detector of frozen high-risk 1501 zero-draft pages.

Uses a different PaddleOCR-v6 text detection model on the actual *source page
rendering*; compares its boxes with the first PaddleOCR-v5 OCR boxes.
Does not yet claim any new box contains a source-priced row: later independent
text recognition and row binding are mandatory.

Checkpointed SQLite and per-page JSON, isolated runtime. Original PDF,
machine OCR, V9, and Registry are read-only.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,sqlite3,math,time
from collections import Counter,defaultdict
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
from paddlex import create_predictor

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
QUEUE=QA/"V13-P0-P1-1986-AUTOMATED-IMAGE-QA-WORKQUEUE.csv"
MACHINE=BASE/"machine-drafts.sqlite3"
OUT=QA/"v14-independent-page-layout-1501"
OUT.mkdir(exist_ok=True)
DATABASE=OUT/"v14-independent-detector-1501.sqlite3"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_det"
def digest(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for data in iter(lambda:f.read(1<<20),b""):h.update(data)
    return h.hexdigest()
def bounds(poly):
    x=[float(p[0]) for p in poly]
    y=[float(p[1]) for p in poly]
    return [min(x),min(y),max(x),max(y)]
def iou(b,c):
    x0=max(b[0],c[0]);y0=max(b[1],c[1])
    x1=min(b[2],c[2]);y1=min(b[3],c[3])
    inter=max(0,x1-x0)*max(0,y1-y0)
    if not inter:return 0.
    area1=max(1,(b[2]-b[0])*(b[3]-b[1]))
    area2=max(1,(c[2]-c[0])*(c[3]-c[1]))
    return inter/(area1+area2-inter)
def proximity(poly,old):
    b=bounds(poly)
    cx=(b[0]+b[2])/2;cy=(b[1]+b[3])/2
    width=max(8,b[2]-b[0]);height=max(7,b[3]-b[1])
    matches=[]
    for c in old:
        if iou(b,c)>=.20:return True
        dist_x=abs((c[0]+c[2])/2-cx)
        dist_y=abs((c[1]+c[3])/2-cy)
        if dist_x<=min(30,width*.4) and dist_y<=min(14,height*.5):
            return True
    return False
def load_work():
    with QUEUE.open("r",encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
    chosen=[r for r in rows if r["recommended_automated_check"]==
      "PP_OCRV6_SOURCE_IMAGE_PRICE_TABLE_CELL_PROPOSAL_AND_PAGE_ROW_COUNT"]
    if len(chosen)!=1501:raise ValueError("Expected 1501 high-risk zero-draft source pages")
    chosen.sort(key=lambda x:(x["risk_tier"],
                              -int(x["known_v12_OCR_held"]),
                              x["source_id"],int(x["page"])))
    return chosen
def check():
    parser=argparse.ArgumentParser()
    parser.add_argument("--max-new-pages",type=int,default=1501)
    cfg=parser.parse_args()
    if not MODEL.joinpath("inference.yml").exists():raise RuntimeError("Offline v6 detector model unavailable")
    work=load_work()
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        available={r[0]:r[1:] for r in db.execute("""
          SELECT page_key,image_path,image_sha256,ocr_json,source_sha256,draft_count
          FROM machine_page_checkpoint WHERE draft_count=0
        """)}
    if len({k for k in available if k in {x["page_key"] for x in work}})!=1501:
        raise ValueError("Frozen machine OCR page source keys not exact")
    with closing(sqlite3.connect(DATABASE)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS independent_page_detection(
           page_key TEXT PRIMARY KEY,source_id TEXT NOT NULL,page_number INTEGER NOT NULL,
           source_sha TEXT NOT NULL,source_ocr_jpg_sha TEXT NOT NULL,
           new_region_count INTEGER NOT NULL,detected_v6_regions INTEGER NOT NULL,
           original_v5_rec_boxes INTEGER NOT NULL,
           novel_right_half_region_count INTEGER NOT NULL,
           primary_v14_price_triples INTEGER NOT NULL,
           source_page_v6_json TEXT NOT NULL,status TEXT NOT NULL,
           completed_utc TEXT NOT NULL
        )""")
        db.commit()
        done={r[0] for r in db.execute(
          "SELECT page_key FROM independent_page_detection WHERE status='DETECTION_DONE'")}
        pending=[x for x in work if x["page_key"] not in done]
        take=pending[:cfg.max_new_pages]
        print("V14_SECOND_LAYOUT_DETECTION",len(work),"DONE_BEFORE",len(done),
              "NEW_TO_RUN",len(take),flush=True)
        if not take:return
        with closing(sqlite3.connect("file:"+(QA/"v14-zero-draft-1501-geometry/v14-geometry-checkpoint.sqlite3").resolve().as_posix()+"?mode=ro",uri=True)) as old:
            positives={x[0]:x[1] for x in old.execute("SELECT page_key,candidate_count FROM page_checks")}
        model=create_predictor(model_name="PP-OCRv6_medium_det",model_dir=str(MODEL),device="cpu")
        print("V14_SECOND_LAYOUT_DETECTOR_INITIALIZED",flush=True)
        count=Counter();start=time.perf_counter()
        for i,row in enumerate(take,1):
            key=row["page_key"];sid=row["source_id"];page=int(row["page"])
            img,imgsha,jpath,sha,drafts=available[key]
            if sha!=row["source_sha"] or drafts!=0:raise ValueError("Original source checkpoint modified")
            if not img or not Path(img).is_file() or digest(img)!=imgsha:
                raise ValueError("Original rendered page JPEG changed: "+key)
            if not jpath or not Path(jpath).is_file():raise ValueError("Primary OCR JSON no longer available")
            old=json.loads(Path(jpath).read_text("utf8"))
            rec_boxes=[list(map(float,b[:4])) for b in old.get("rec_boxes",[]) if isinstance(b,(list,tuple)) and len(b)>=4]
            try:
                result=list(model.predict(input=str(Path(img))))
                if len(result)!=1:raise ValueError("V6 detector returned multiple or zero pages")
                raw=result[0].json
                payload=raw.get("res",raw)
                polys=payload.get("dt_polys",[])
                scores=payload.get("dt_scores",[])
                if len(polys)!=len(scores):raise ValueError("Detector score/region count mismatch")
                unmatched=[]
                for j,polygon in enumerate(polys):
                    p=polygon.tolist() if hasattr(polygon,"tolist") else polygon
                    if not proximity(p,rec_boxes):
                        unmatched.append(dict(polygon=p,bounds=bounds(p),
                          score=float(scores[j])))
                # Preserve exact independent detector polygons for future
                # OCRv6 reading of boxes not seen by PaddleOCRv5.
                safe_name=key.split(":")[0][:18]+"-p"+str(page).zfill(5)+".json"
                json_file=OUT/safe_name
                output=dict(source_id=sid,source_page=page,original_source_sha=sha,
                    original_machine_jpeg_sha=imgsha,
                    independent_detection_model="PP-OCRv6_medium_det",
                    all_detected_polygons_count=len(polys),
                    old_recognized_box_count=len(rec_boxes),
                    unmatched_detection_proposals=unmatched,
                    unmatched_detected_regions_never_claimed_as_priced_rows=True,
                    estimated_source_row_price_recall_not_measured=True)
                json_file.write_text(json.dumps(output,ensure_ascii=False,separators=(",",":")),
                                     encoding="utf8")
                # This metric only prioritizes crop recognition; not a
                # confirmation that the region is in a pricing table.
                from PIL import Image
                with Image.open(img) as im:width=im.width
                right=sum(x["bounds"][0]>=width*.52 for x in unmatched)
                status="DETECTION_DONE"
                cnt=len(unmatched);counts=len(polys)
                count["successful"]+=1
                count["unmatched_regions"]+=cnt
            except Exception as error:
                status="DETECTION_ERROR_RETRY_REQUIRED"
                json_file=OUT/("error-"+key[:17]+"-p"+str(page)+".json")
                json_file.write_text(json.dumps(dict(error_type=type(error).__name__,
                           source_id=sid,page=page),ensure_ascii=False),encoding="utf8")
                cnt=0;counts=0;right=0
                count["errors"]+=1
            db.execute("""INSERT OR REPLACE INTO independent_page_detection
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (key,sid,page,sha,imgsha,cnt,counts,len(rec_boxes),right,
                 positives.get(key,0),str(json_file),status,
                 datetime.now(timezone.utc).isoformat()))
            if i%10==0:
                db.commit()
                print("V14_SECOND_DETECTION_PAGE_PROGRESS",i,"/",len(take),
                    "SUCCESS",count["successful"],"ERROR",count["errors"],
                    "NEW_BOXES_NEED_TEXT_READING",count["unmatched_regions"],
                    "TIME_S",round(time.perf_counter()-start,1),flush=True)
        db.commit()
        total=db.execute("SELECT count(*) FROM independent_page_detection WHERE status='DETECTION_DONE'").fetchone()[0]
        errs=db.execute("SELECT count(*) FROM independent_page_detection WHERE status!='DETECTION_DONE'").fetchone()[0]
        overall=db.execute("SELECT coalesce(sum(new_region_count),0) FROM independent_page_detection WHERE status='DETECTION_DONE'").fetchone()[0]
        final=dict(utc=datetime.now(timezone.utc).isoformat(),
           target_high_risk_zero_draft_pages=1501,independent_detector_completed_pages=total,
           detector_error_pages=errs,independent_new_text_region_proposals=overall,
           all_new_regions_require_independent_TEXT_RECOGNITION_before_any_row_hypothesis=True,
           OCRv6_detector_is_not_full_source_picture_price_line_audit=True,
           original_OCR_V9_and_Registry_unmodified=True)
        (OUT/"v14-independent-detector-progress.json").write_text(json.dumps(final,ensure_ascii=False,indent=2),encoding="utf8")
        print("RESULT",json.dumps(final,ensure_ascii=False),flush=True)
if __name__=="__main__":check()

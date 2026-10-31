"""V15 blind 64 source-page pilot: independent PP-OCRv6 page text detection.

Source sample is fixed and randomly stratified P0/P1/P2/P3, 16 each;
we do not use original OCR/text before running v6 detection. We record
source-page fingerprint, page image, counts and bounding rectangles.
After independent detection only, attach machine metadata for disagreement
triage. This is NOT human source-image priced-row ground truth and may
not certify 99% accuracy or recall.

Use isolated paddleX 3.7.2 runtime with offline medium_det; resumable SQLite.
"""
from __future__ import annotations
import argparse,csv,json,sqlite3,hashlib,os,time
from pathlib import Path
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timezone
from paddlex import create_predictor

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
SAMPLE=QA/"V13-64-STRATIFIED-SOURCE-PAGE-BLIND-QA-PILOT.csv"
MACHINE=BASE/"machine-drafts.sqlite3"
OUT=QA/"v15-independent-64-blind-source-pages"
OUT.mkdir(exist_ok=True)
DB=OUT/"v15-independent-v6-page-detection.sqlite3"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_det"

def digest(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for blob in iter(lambda:f.read(1<<20),b""):h.update(blob)
    return h.hexdigest()
def prep():
    with SAMPLE.open(encoding="utf-8-sig",newline="") as f:raw=list(csv.DictReader(f))
    if len(raw)!=64 or len({(x["source_sha"],x["page"]) for x in raw})!=64:
        raise ValueError("Source cohort unexpectedly changed")
    if Counter(r["risk_tier"] for r in raw)!={"P0":16,"P1":16,"P2":16,"P3":16}:
        raise ValueError("Blind design not 16 per source-tier")
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        original={(r[0],int(r[1])):r[2:] for r in db.execute("""
           SELECT source_sha256,page_number,image_path,image_sha256,
                  status,draft_count,ocr_json
           FROM machine_page_checkpoint
        """)}
    return raw,original
def run():
    a=argparse.ArgumentParser()
    a.add_argument("--max-new-pages",type=int,default=64)
    cfg=a.parse_args()
    if not MODEL.joinpath("inference.yml").exists():
        raise RuntimeError("Offline v6 model missing")
    rows,machine=prep()
    with closing(sqlite3.connect(DB)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS blind_source_page_detection(
          source_sha TEXT NOT NULL,page INTEGER NOT NULL,source_id TEXT NOT NULL,
          sample_stratum TEXT NOT NULL,source_jpg_sha TEXT NOT NULL,
          v6_detected_box_count INTEGER NOT NULL,
          v6_detector_boxes_json TEXT NOT NULL,
          full_original_image_sha_verified INTEGER NOT NULL,
          original_machine_status TEXT NOT NULL,
          original_machine_draft_rows INTEGER NOT NULL,
          detector_state TEXT NOT NULL,
          detected_utc TEXT NOT NULL,
          PRIMARY KEY(source_sha,page)
        )""")
        defined={r[1] for r in db.execute("PRAGMA table_info(blind_source_page_detection)")}
        if "raster_origin" not in defined:
            db.execute("ALTER TABLE blind_source_page_detection ADD COLUMN raster_origin TEXT NOT NULL DEFAULT 'FROZEN_MACHINE_RENDER'")
        if "raster_path" not in defined:
            db.execute("ALTER TABLE blind_source_page_detection ADD COLUMN raster_path TEXT NOT NULL DEFAULT ''")
        db.commit()
        done={(x[0],int(x[1])) for x in db.execute(
            "SELECT source_sha,page FROM blind_source_page_detection WHERE detector_state='V6_INDEPENDENT_PAGE_DETECTED'")}
        pending=[r for r in rows if (r["source_sha"],int(r["page"])) not in done]
        take=pending[:cfg.max_new_pages]
        print("BLIND_SOURCE_SAMPLE_SLOTS",len(rows),"DONE_BEFORE",len(done),
            "DETECT_THIS_RUN",len(take),flush=True)
        if not take:return
        model=create_predictor(model_name="PP-OCRv6_medium_det",model_dir=str(MODEL),device="cpu")
        print("V6_INDEPENDENT_DETECTOR_READY",flush=True)
        pdf_verified=set();count=Counter();t=time.perf_counter()
        for i,r in enumerate(take,1):
            k=(r["source_sha"],int(r["page"]))
            if k not in machine:raise ValueError("Original machine source page missing")
            img,jhash,m_status,mdraft,oldocr=machine[k]
            if k[0] not in pdf_verified:
                filename=Path(r["source_file"])
                if not filename.is_file() or digest(filename)!=k[0]:
                    raise ValueError("Source PDF SHA not verified")
                pdf_verified.add(k[0])
            if img and jhash and Path(img).is_file():
                if digest(img)!=jhash:
                    raise ValueError("Original page raster SHA not verified")
                page_image=Path(img);page_image_sha=jhash
                render_type="FROZEN_MACHINE_RENDER"
            else:
                # Keep pages with missing historical machine raster in random sample.
                import pypdfium2 as pdfium
                pdf=pdfium.PdfDocument(str(filename))
                try:
                    if k[1]<1 or k[1]>len(pdf):
                        raise ValueError("Sampled page does not exist in source PDF")
                    image=pdf[k[1]-1].render(scale=2.0).to_pil().convert("RGB")
                    page_image=OUT/(k[0][:16]+"-p"+str(k[1]).zfill(5)+"-source-rerender.jpg")
                    image.save(page_image,quality=93)
                    page_image_sha=digest(page_image)
                finally:pdf.close()
                render_type="RENDERED_FROM_HASH_VERIFIED_ORIGINAL_PDF_V15"
                count["rerendered_missing_machine_images"]+=1
            result=list(model.predict(input=str(page_image)))
            if len(result)!=1:raise ValueError("Unexpected source V6 full page")
            raw=result[0].json.get("res",result[0].json)
            polys=raw.get("dt_polys",[])
            scores=raw.get("dt_scores",[])
            if len(polys)!=len(scores):raise ValueError("Source box score count mismatch")
            saved=[]
            for score,poly in zip(scores,polys):
                pts=poly.tolist() if hasattr(poly,"tolist") else poly
                xs=[float(x[0]) for x in pts];ys=[float(x[1]) for x in pts]
                saved.append(dict(box=[round(min(xs),2),round(min(ys),2),
                                       round(max(xs),2),round(max(ys),2)],
                                  confidence=round(float(score),5)))
            db.execute("""INSERT INTO blind_source_page_detection
                (source_sha,page,source_id,sample_stratum,source_jpg_sha,
                 v6_detected_box_count,v6_detector_boxes_json,full_original_image_sha_verified,
                 original_machine_status,original_machine_draft_rows,detector_state,detected_utc,
                 raster_origin,raster_path) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (k[0],k[1],r["source_id"],r["risk_tier"],page_image_sha,len(saved),
               json.dumps(saved,separators=(",",":")),1,m_status,int(mdraft),
               "V6_INDEPENDENT_PAGE_DETECTED",datetime.now(timezone.utc).isoformat(),
               render_type,str(page_image)))
            count[r["risk_tier"]]+=1
            if i%8==0:
                db.commit()
                print("V15_BLIND_DETECTION_CHECKPOINT",i,"/",len(take),
                  "TIER_COUNT",dict(count),"TIME_SECONDS",round(time.perf_counter()-t,1),flush=True)
        db.commit()
        totals=db.execute("SELECT sample_stratum,count(*) FROM blind_source_page_detection GROUP BY sample_stratum").fetchall()
        current=db.execute("SELECT count(*) FROM blind_source_page_detection").fetchone()[0]
        summary=dict(utc=datetime.now(timezone.utc).isoformat(),
          fixed_random_source_page_samples=64,
          independently_detected_source_pages=current,
          detector_sample_per_tier=dict(totals),
          full_source_PDF_and_render_sha_verified=True,
          missing_machine_images_independently_regenerated=db.execute(
              "SELECT count(*) FROM blind_source_page_detection WHERE raster_origin='RENDERED_FROM_HASH_VERIFIED_ORIGINAL_PDF_V15'").fetchone()[0],
          source_printed_price_detail_lines_counted=False,
          source_visual_truth_recall_estimated=False,
          no_source_PDF_machine_V9_or_price_registry_writes=True)
        (OUT/"v15-source-blind-64-detector-summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
        print("RESULT",json.dumps(summary,ensure_ascii=False),flush=True)
if __name__=="__main__":run()

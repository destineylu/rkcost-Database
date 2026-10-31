"""Independent OCRv6 text region detection on the PRE-FROZEN 64-page
stratified blind source sample (16 each P0/P1/P2/P3).

Purpose: detect false-negative risk on pages not prioritized by primary OCR.
Source PDF/JPEG SHA checked; human visual source-price ground truth still
unrecorded. Never treat this as a statistical '99% accuracy' certificate.
"""
from __future__ import annotations
import json,csv,sqlite3,hashlib,sys,time,collections,math
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
from paddlex import create_predictor
from v14_independent_layout_1501 import proximity

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
MACHINE=BASE/"machine-drafts.sqlite3"
QUEUE=QA/"V13-64-STRATIFIED-SOURCE-PAGE-BLIND-QA-PILOT.csv"
OUT=QA/"v14-blind-64-original-image-sample"
OUT.mkdir(parents=True,exist_ok=True)
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_det"
def sha(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for part in iter(lambda:f.read(1048576),b""):h.update(part)
    return h.hexdigest()
def csv_write(p,records):
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        wr=csv.DictWriter(f,fieldnames=list(records[0]),extrasaction="ignore")
        wr.writeheader();wr.writerows(records)
    tmp.replace(p)
def main():
    with QUEUE.open("r",encoding="utf-8-sig",newline="") as f:cohort=list(csv.DictReader(f))
    if len(cohort)!=64 or collections.Counter(x["risk_tier"] for x in cohort)!=dict(P0=16,P1=16,P2=16,P3=16):
        raise ValueError("Blinded source page sample is not 16 pages per risk stratum")
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        data={(x[0],int(x[1])):dict(zip(("sha","source_path","jpg","image_sha","ocr_path","drafts","status"),x[2:]))
              for x in db.execute("""
                select c.source_id,c.page_number,c.source_sha256,d.source_path,
                       c.image_path,c.image_sha256,c.ocr_json,c.draft_count,c.status
                from machine_page_checkpoint c join source_documents d on d.sha=c.source_sha256
              """)}
    result=[];files_checked={};pages_checked={};categories=collections.Counter()
    model=create_predictor(model_name="PP-OCRv6_medium_det",model_dir=str(MODEL),device="cpu")
    print("INDEPENDENT_BLIND_PDF_SOURCE_DETECTOR_INITIALIZED",flush=True)
    for i,record in enumerate(cohort,1):
        sid=record["source_id"];page=int(record["page"]);key=(sid,page)
        origin=data.get(key)
        if not origin or origin["sha"]!=record["source_sha"]:
            raise ValueError("Source sample does not match frozen OCR checkpoint")
        path=origin["source_path"];jpg=origin["jpg"]
        if origin["sha"] not in files_checked:
            if sha(path)!=origin["sha"]:raise ValueError("Original PDF changed")
            files_checked[origin["sha"]]=True
        if not jpg or not Path(jpg).is_file():raise ValueError("No original PDF source rendering")
        if jpg not in pages_checked:
            if sha(jpg)!=origin["image_sha"]:raise ValueError("Original source JPEG changed")
            pages_checked[jpg]=True
        existing=[]
        if origin["ocr_path"] and Path(origin["ocr_path"]).is_file():
            saved=json.loads(Path(origin["ocr_path"]).read_text("utf8"))
            existing=[list(map(float,b[:4])) for b in saved.get("rec_boxes",[])
                if isinstance(b,(list,tuple)) and len(b)==4]
        output=list(model.predict(input=str(jpg)))
        if len(output)!=1:raise ValueError("V6 detector returned unexpected page")
        d=output[0].json.get("res",output[0].json)
        polys=d["dt_polys"]
        misses=0;newcoords=[]
        for j,z in enumerate(polys):
            poly=z.tolist() if hasattr(z,"tolist") else z
            if not proximity(poly,existing):
                misses+=1
                if len(newcoords)<30:
                    newcoords.append([[round(float(c),2) for c in p] for p in poly])
        # A nontrivial independent detection gap on any page, especially
        # lower-risk P2/P3, is a source audit priority; it is not evidence
        # by itself of a missed priced line.
        status=("INDEPENDENT_DETECTION_HAS_UNMATCHED_REGIONS"
            if misses else "NO_EXTRA_TEXT_REGIONS_DETECTED_STILL_NOT_SOURCE_VERIFIED")
        categories[record["risk_tier"]]+=1
        original=dict(risk_tier=record["risk_tier"],source_id=sid,page=page,
             source_sha256=origin["sha"],original_pdf_path=path,
             original_pdf_page_image_sha256=origin["image_sha"],
             original_machine_status=origin["status"],
             original_machine_draft_rows=origin["drafts"],
             original_OCR_rec_boxes=len(existing),
             independent_V6_detected_regions=len(polys),
             unmatched_original_image_text_regions=misses,
             independent_v6_only_region_risk=status,
             original_source_PDF_independently_sha_verified=True,
             true_PDF_printed_price_line_count_not_checked=True,
             source_page_price_accuracy_not_estimated=True,
             source_page_visual_human_verified=False)
        result.append(original)
        (OUT/(origin["sha"][:18]+f"-p{page:05d}.json")).write_text(
            json.dumps(dict(**original,independent_detector_polygon_samples=newcoords),
                       ensure_ascii=False,indent=2),encoding="utf8")
        if i%8==0:
            print("V14_BLIND_64_PAGES",i,"/",len(cohort),
              "PAGE_FIGURE_TOTAL",sum(x["independent_V6_detected_regions"] for x in result),
              "UNMATCHED_DET_BOXES",sum(x["unmatched_original_image_text_regions"] for x in result),
              flush=True)
    if len(result)!=64:raise ValueError("Blinded sample not fully checked")
    csv_write(OUT/"V14-64-BLIND-STRATIFIED-SOURCE-INDEPENDENT-DETECTION.csv",result)
    risk={tier:dict(pages=sum(x["risk_tier"]==tier for x in result),
             pages_with_unmatched_detection=sum(x["risk_tier"]==tier and
                x["unmatched_original_image_text_regions"]>0 for x in result),
             unmatched_detection_regions=sum(x["unmatched_original_image_text_regions"]
                for x in result if x["risk_tier"]==tier)) for tier in ("P0","P1","P2","P3")}
    summary=dict(utc=datetime.now(timezone.utc).isoformat(),
        total_blind_original_source_pages=64,
        original_source_PDFs_sha_verified=len(files_checked),
        number_stratified_by_risk=dict(categories),
        independent_v6_detection_difference_by_stratum=risk,
        original_images_human_truth_priced_row_counts_completed=0,
        real_source_printed_price_line_recall_and_numeric_precision_not_certified=True,
        no_99_percent_accuracy_claim_from_64_pages=True,
        V9_and_Registry_unchanged=True)
    (OUT/"V14-64-BLIND-DETECTION-SUMMARY.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print("RESULT",json.dumps(summary,ensure_ascii=False),flush=True)
if __name__=="__main__":main()

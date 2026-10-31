"""V15 independent text OCR of *all detected regions* in randomly sampled P3 pages.

This is a source-PDF-image-based anti-false-negative probe. P3 means there
were no STRONG v5 price indications, not that a page is free of price lines.
Independent v6 detection was already completed for 16/16 P3 samples and
each original rendered JPEG is SHA-verified (or re-rendered from SHA-verified
original PDF). Read all 16 P3 page regions with an offline v6 model.

No source/page errors become 'absence confirmed'. This does NOT label actual
printed priced-row counts or certify source completeness.
"""
from __future__ import annotations
import argparse,sqlite3,json,re,hashlib,time,csv
from pathlib import Path
from collections import Counter
from contextlib import closing
from datetime import datetime,timezone
from PIL import Image
from paddlex import create_predictor

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
OUT=QA/"v15-independent-64-blind-source-pages"
DETECT=OUT/"v15-independent-v6-page-detection.sqlite3"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"
JOURNAL=OUT/"v15-P3-all-detected-source-regions-ppocrv6-readback.jsonl"
SUMMARY=OUT/"v15-P3-16-source-pages-independent-recognition-summary.json"
PRICE=re.compile(r"单价|综合单价|含税|合价|金额|总价|总计|工程量|数量|Unit\s*Price|Amount|Quotation|Total|Qty|Quantity|RATE",re.I)
CODE=re.compile(r"(?<!\d)\d{10,12}(?!\d)")
NUM=re.compile(r"^[¥￥$]?\s*[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,12})(?:\.\d{1,5})?\s*$")
def sha(f):
    h=hashlib.sha256()
    with Path(f).open("rb") as o:
        for block in iter(lambda:o.read(1<<20),b""):h.update(block)
    return h.hexdigest()
def pages():
    with closing(sqlite3.connect("file:"+DETECT.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        data=db.execute("""SELECT source_sha,page,source_id,source_jpg_sha,
                   v6_detector_boxes_json,raster_origin,raster_path
          FROM blind_source_page_detection
          WHERE sample_stratum='P3' AND detector_state='V6_INDEPENDENT_PAGE_DETECTED'
          ORDER BY source_id,page""").fetchall()
    if len(data)!=16:raise ValueError("Exactly 16 independent P3 source pages required")
    return data
def kind(text,score):
    if score<.85:return "V6_TEXT_LOW_CONFIDENCE"
    if PRICE.search(text):return "SOURCE_PRICE_OR_QUANTITY_HEADER_POSSIBLE"
    if CODE.search(text):return "SOURCE_ITEM_CODE_POSSIBLE"
    if NUM.fullmatch(text):return "SOURCE_NUMERIC_CELL_POSSIBLE"
    return "OTHER_SOURCE_TEXT_NOT_PRICE_PROOF"
def source_image(sha0,page,raster_path,render_type):
    path=Path(raster_path) if raster_path else None
    if path and path.is_file():return path
    with closing(sqlite3.connect("file:"+(ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/machine-drafts.sqlite3").resolve().as_posix()+"?mode=ro",uri=True)) as db:
        image=db.execute("select image_path from machine_page_checkpoint where source_sha256=? and page_number=?",(sha0,page)).fetchone()
    if image and image[0] and Path(image[0]).is_file():return Path(image[0])
    raise ValueError("Cannot access SHA-verified source raster")
def run():
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-new-pages",type=int,default=16)
    cfg=ap.parse_args()
    allpages=pages()
    done=Counter();prior={}
    if JOURNAL.is_file():
        for line in JOURNAL.read_text("utf8").splitlines():
            d=json.loads(line)
            key=(d["source_sha"],int(d["page"]),int(d["source_box_index"]))
            if key in prior:raise ValueError("Repeat P3 OCR source detection box")
            prior[key]=d
            done[(d["source_sha"],int(d["page"]))]+=1
    todo=[]
    for source,page,sid,jsha,raw,origin,path in allpages:
        boxes=json.loads(raw)
        if len(boxes)!=len({i for i in range(len(boxes))}):raise ValueError("Box indexing malformed")
        if done[(source,page)]<len(boxes):
            todo.append((source,page,sid,jsha,boxes,origin,path))
    todo=todo[:cfg.max_new_pages]
    print("V15_P3_INDEPENDENT_SOURCE_PAGES",len(allpages),
          "DONE_FULL_PAGES",len(allpages)-len([x for x in allpages if done[(x[0],x[1])]<len(json.loads(x[4]))]),
          "NEW_PAGE_BATCH",len(todo),flush=True)
    if not todo:return
    engine=create_predictor(model_name="PP-OCRv6_medium_rec",model_dir=str(MODEL),device="cpu")
    print("V15_P3_INDEPENDENT_TEXT_RECOGNIZER_READY",flush=True)
    speed=time.perf_counter();cats=Counter()
    with JOURNAL.open("a",encoding="utf8",newline="\n") as f:
        for i,(source,page,sid,jsha,boxes,origin,raster) in enumerate(todo,1):
            path=source_image(source,page,raster,origin)
            if sha(path)!=jsha:raise ValueError("P3 original image changed")
            with Image.open(path) as image:
                img=image.convert("RGB")
                for boxid,item in enumerate(boxes):
                    key=(source,page,boxid)
                    if key in prior:continue
                    x0,y0,x1,y1=[float(x) for x in item["box"]]
                    x0=max(0,int(x0)-5);x1=min(img.width,int(x1)+6)
                    y0=max(0,int(y0)-5);y1=min(img.height,int(y1)+6)
                    if x1<=x0 or y1<=y0:raise ValueError("Invalid V6 independent detected source text bounding box")
                    region=img.crop((x0,y0,x1,y1))
                    region=region.resize((max(20,region.width*3),max(20,region.height*3)),Image.Resampling.LANCZOS)
                    imgpath=OUT/("p3-"+source[:12]+"-p"+str(page)+"-box"+str(boxid)+".png")
                    region.save(imgpath,optimize=True)
                    output=list(engine.predict(input=str(imgpath)))
                    if len(output)!=1:raise ValueError("V6 source box recognition returned invalid count")
                    rr=output[0].json.get("res",output[0].json)
                    txt=str(rr.get("rec_text","")).strip()
                    score=float(rr.get("rec_score") or 0)
                    label=kind(txt,score)
                    entry=dict(source_sha=source,source_id=sid,page=page,source_box_index=boxid,
                          independent_page_region_box=item["box"],
                          independent_region_detector_confidence=item["confidence"],
                          V6_second_text=txt,V6_rec_confidence=round(score,5),
                          text_signal=label,source_original_image_SHA=jsha,
                          sampled_stratum="P3",source_image_full_page_pixel_ref=str(path),
                          source_crop_SHA=sha(imgpath),
                          printed_row_price_confirmation=False,
                          original_PDF_line_count_unverified=True)
                    f.write(json.dumps(entry,ensure_ascii=False,separators=(",",":"))+"\n")
                    f.flush();cats[label]+=1
            print("P3_SOURCE_PAGE_READBACK",i,"/",len(todo),sid,page,
                  "boxes",len(boxes),"signal_count",dict(cats),
                  "elapsed_s",round(time.perf_counter()-speed,1),flush=True)
    completed=[json.loads(x) for x in JOURNAL.read_text("utf8").splitlines()]
    seen=Counter((x["source_sha"],int(x["page"])) for x in completed)
    clean=sum(seen[(src,pg)]==len(json.loads(raw))
              for src,pg,sid,sha0,raw,orig,path in allpages)
    report=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),
      randomly_sampled_P3_original_source_pages=16,
      P3_pages_all_regions_V6_recognized=clean,
      PP_OCRv6_independent_boxes_reOCRed=len(completed),
      suspected_price_numeric_or_BOQ_header_text_tokens=sum(x["text_signal"] in
         ("SOURCE_PRICE_OR_QUANTITY_HEADER_POSSIBLE","SOURCE_ITEM_CODE_POSSIBLE",
          "SOURCE_NUMERIC_CELL_POSSIBLE") for x in completed),
      signals_by_type=dict(Counter(x["text_signal"] for x in completed)),
      no_original_quoted_price_row_count_has_been_certified=True,
      no_pricing_registry_or_V9_changes=True)
    SUMMARY.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print("SUMMARY",json.dumps(report,ensure_ascii=False),flush=True)
if __name__=="__main__":run()

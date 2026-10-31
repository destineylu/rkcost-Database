"""Read OCRv6 text within independently detected v6-only page regions.

Must run in isolated Paddlex3.7.2 environment. Source JPEGs SHA checked.
Checkpointed JSONL (one v6-only region per row), read-only originals.
No region is automatically promoted to a priced BOQ row.
"""
from __future__ import annotations
import argparse,json,csv,sqlite3,hashlib,re,time
from pathlib import Path
from collections import Counter
from contextlib import closing
from PIL import Image
from paddlex import create_predictor
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
DB=BASE/"machine-drafts.sqlite3"
DET=QA/"v14-independent-page-layout-1501"
DET_DB=DET/"v14-independent-detector-1501.sqlite3"
JOURNAL=DET/"v14-new-independent-detected-region-v6-text.jsonl"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"
CROPS=DET/"new-region-original-images"
CROPS.mkdir(parents=True,exist_ok=True)
NUMERIC=re.compile(r"^[¥￥$]?\s*[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.\d{1,4})?$")
PRICE=re.compile(r"单价|合价|金额|数量|工程量|综合单价|Unit\s*Price|Amount|Quantity|Qty",re.I)
CODE=re.compile(r"(?<!\d)\d{9,12}(?!\d)")
def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(1<<20),b""):h.update(block)
    return h.hexdigest()
def key_for(sha_value,page,original_region):
    return hashlib.sha256((sha_value+":"+str(page)+":"+json.dumps(original_region,
         sort_keys=True,separators=(",",":"))).encode("utf8")).hexdigest()[:24]
def source_regions():
    with closing(sqlite3.connect("file:"+DET_DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        current=db.execute("""SELECT page_key,source_id,page_number,source_sha,
             source_ocr_jpg_sha,source_page_v6_json
             FROM independent_page_detection WHERE status='DETECTION_DONE'
             ORDER BY source_id,page_number""").fetchall()
    src=[]
    for page_key,sid,page,pdfsha,jpgsha,file in current:
        d=json.loads(Path(file).read_text("utf8"))
        if d["original_source_sha"]!=pdfsha or d["original_machine_jpeg_sha"]!=jpgsha:
            raise ValueError("V14 detector page source fingerprint changed")
        for r in d["unmatched_detection_proposals"]:
            src.append(dict(key=key_for(pdfsha,page,r),page_key=page_key,
                source_id=sid,page=page,sha=pdfsha,jpgsha=jpgsha,region=r))
    if len(src)!=len({x["key"] for x in src}):
        raise ValueError("Two detector region identities collide")
    return src,len(current)
def recognize(model,img,box,key):
    x0,y0,x1,y1=map(float,box)
    x0=max(0,int(x0)-7);y0=max(0,int(y0)-6)
    x1=min(img.width,int(x1)+8);y1=min(img.height,int(y1)+7)
    if x1<=x0 or y1<=y0:raise ValueError("Bad v6 detected crop")
    crop=img.crop((x0,y0,x1,y1))
    crop=crop.resize((max(20,crop.width*3),max(20,crop.height*3)),Image.Resampling.LANCZOS)
    path=CROPS/(key+".png")
    crop.save(path,optimize=True)
    x=list(model.predict(input=str(path)))
    if len(x)!=1:raise ValueError("v6 result count differs from one crop")
    d=x[0].json.get("res",x[0].json)
    return str(d.get("rec_text","")).strip(),float(d.get("rec_score") or 0),str(path),sha(path)
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-new-regions",type=int,default=100)
    cfg=ap.parse_args()
    all_regions,pages=source_regions()
    old={}
    if JOURNAL.exists():
        for line in JOURNAL.read_text("utf8").splitlines():
            r=json.loads(line)
            if r["region_key"] in old:raise ValueError("Duplicate OCRv6 new region checkpoint")
            old[r["region_key"]]=r
    chosen=[r for r in all_regions if r["key"] not in old][:cfg.max_new_regions]
    print("V14_NEW_DETECTION_RECOGNITION",len(chosen),"of",len(all_regions),
       "SOURCE_PAGES_CURRENTLY_DETECTED",pages,"PREVIOUS_REGIONS",len(old),flush=True)
    if not chosen:return
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        source_jpg={a[0]:(a[1],a[2],a[3]) for a in db.execute("""
          SELECT page_key,image_path,image_sha256,source_sha256 FROM machine_page_checkpoint
        """)}
    model=create_predictor(model_name="PP-OCRv6_medium_rec",model_dir=str(MODEL),device="cpu")
    print("V14_INDEPENDENT_TEXT_RECOGNIZER_READY",flush=True)
    images={};counter=Counter();start=time.perf_counter()
    with JOURNAL.open("a",encoding="utf8",newline="\n") as out:
        for i,r in enumerate(chosen,1):
            src=source_jpg.get(r["page_key"])
            if not src or src[1]!=r["jpgsha"] or src[2]!=r["sha"]:
                raise ValueError("Original frozen machine source mismatch")
            if src[0] not in images:
                if sha(src[0])!=r["jpgsha"]:raise ValueError("Original JPG source sha mismatch")
                images[src[0]]=Image.open(src[0]).convert("RGB")
            text,score,path,hashval=recognize(model,images[src[0]],r["region"]["bounds"],r["key"])
            if score<.86:
                risk="SECOND_OCR_LOW_CONFIDENCE"
            elif PRICE.search(text):
                risk="PRICE_TABLE_HEADER_POSSIBLE"
            elif CODE.search(text):
                risk="BOQ_CODE_POSSIBLE"
            elif NUMERIC.fullmatch(text):
                risk="NUMBER_MAY_NEED_QTY_PRICE_LINE_BINDING"
            else:
                risk="OTHER_OR_UNCLEAR_TEXT_NOT_PRICED_ROW_PROOF"
            data=dict(region_key=r["key"],page_key=r["page_key"],
               source_id=r["source_id"],source_pdf_page=r["page"],
               source_pdf_sha=r["sha"],source_jpeg_sha=r["jpgsha"],
               independent_detector="PP-OCRv6_medium_det",
               independent_recognizer="PP-OCRv6_medium_rec",
               region_boxes=r["region"]["bounds"],
               detection_confidence=r["region"]["score"],
               second_OCR_text=text,second_OCR_score=round(score,4),
               text_risk=risk,original_source_crop=path,crop_sha256=hashval,
               accepted_BOQ_price_row=False,
               source_complete_price_rows_not_independently_counted=True)
            out.write(json.dumps(data,ensure_ascii=False,separators=(",",":"))+"\n")
            out.flush();counter[risk]+=1
            if i%20==0:print("V14_UNMATCHED_TEXT_READBACK",i,"/",len(chosen),
              "counts",dict(counter),"elapsed",round(time.perf_counter()-start,1),flush=True)
    print("RESULT",json.dumps(dict(new_regions_read=len(chosen),
       total_journal_rows=len(old)+len(chosen),risk_counts=dict(counter),
       not_yet_all_1501_page_detector_finished=pages<1501,
       no_official_price_DB_writes=True),ensure_ascii=False),flush=True)
if __name__=="__main__":main()

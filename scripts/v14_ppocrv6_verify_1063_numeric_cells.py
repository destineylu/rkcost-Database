"""V14 independent PP-OCRv6 numeric readback for 1063 previously unlisted
zero-draft primary-OCR price triples. Resume-safe isolated JSONL.

The source is SHA-checked original machine OCR JPEG, NOT prior OCR text.
No source price can be accepted solely because arithmetic matches.
Does not modify source PDF, machine database, V9, or price registry.

Run: PYTHONPATH=runtime/v13-paddlex-3.7.2 python -u
    scripts/v14_ppocrv6_verify_1063_numeric_cells.py --max-new-rows 100
"""
from __future__ import annotations
import argparse,csv,hashlib,json,sqlite3,time
from pathlib import Path
from collections import defaultdict,Counter
from decimal import Decimal,InvalidOperation
from PIL import Image
from paddlex import create_predictor

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
OUT=QA/"v14-zero-draft-1501-geometry"
CSV=OUT/"v14-novel-price-triples-awaiting-second-ocr.csv"
JOURNAL=OUT/"v14-1063-v6-cell-independent-readback.jsonl"
SUMMARY=OUT/"v14-1063-v6-cell-progress.json"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"
MODEL_NAME="PP-OCRv6_medium_rec"
def digest(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for block in iter(lambda:f.read(1<<20),b""):h.update(block)
    return h.hexdigest()
def norm_amount(s):
    s=str(s).strip().replace("￥","").replace("¥","").replace("$","")
    s=s.replace(",","").replace("，","").replace(" ","")
    if not s:return None
    try:return Decimal(s)
    except InvalidOperation:return None
def read():
    with CSV.open("r",encoding="utf-8-sig",newline="") as f:a=list(csv.DictReader(f))
    if len(a)!=1063 or len({r["v14_row_evidence_key"] for r in a})!=1063:
        raise ValueError("Frozen V14 novel 1063-source queue changed")
    return a
def crop(img,rect):
    left,top,right,bottom=map(float,rect)
    x0=max(0,int(left)-5);x1=min(img.width,int(right)+7)
    y0=max(0,int(top)-5);y1=min(img.height,int(bottom)+6)
    if x1<=x0 or y1<=y0:raise ValueError("Invalid OCR bound")
    tile=img.crop((x0,y0,x1,y1))
    if tile.width<8 or tile.height<7:raise ValueError("Very small numeric field crop")
    tile=tile.resize((tile.width*3,tile.height*3),Image.Resampling.LANCZOS)
    return tile,[x0,y0,x1,y1]
def infer(model,img,rect,key,role):
    tile,bbox=crop(img,rect)
    filename=OUT/(f"{key}-{role}-v6.png")
    tile.save(filename,optimize=True)
    output=list(model.predict(input=str(filename)))
    if len(output)!=1:raise ValueError("OCRv6 predicted unexpected crop batch")
    res=output[0].json
    value=res.get("res",res)
    return dict(text=str(value.get("rec_text","")).strip(),
          score=float(value.get("rec_score") or 0),
          image_crop=str(filename),source_box=bbox,
          crop_sha256=digest(filename))
def compare(expected,second):
    a,b=norm_amount(expected),norm_amount(second["text"])
    if a is None:return "SOURCE_PRIMARY_AMOUNT_NOT_NUMERIC"
    if b is None:return "V6_CANNOT_READ_NUMERIC_FIELD"
    if second["score"]<.88:return "V6_NUMERIC_LOW_CONFIDENCE"
    if a==b:return "V5_V6_NUMERIC_EXACT_MATCH"
    if abs(a-b)<=Decimal(".005"):return "V5_V6_NUMERIC_ROUNDING_MATCH"
    return "V5_V6_NUMERIC_DISAGREE"
def main():
    args=argparse.ArgumentParser()
    args.add_argument("--max-new-rows",type=int,default=1063)
    cfg=args.parse_args()
    if not MODEL.joinpath("inference.yml").is_file():raise RuntimeError("Offline OCRv6 local model unavailable")
    rows=read();cs=digest(CSV)
    existing={}
    if JOURNAL.exists():
        for line in JOURNAL.read_text("utf8").splitlines():
            entry=json.loads(line)
            key=entry["v14_row_evidence_key"]
            if key in existing:raise ValueError("Duplicate second OCR checkpoint")
            if entry["frozen_v14_source_CSV_SHA256"]!=cs:raise ValueError("V14 source cohort changed")
            existing[key]=entry
    # Source-diversity selection: round robin among SHA-identified PDFs, while
    # each PDF is sorted by page/row coordinate. Hash and render reads are
    # shared by in-process file cache.
    groups=defaultdict(list)
    for r in rows:
        if r["v14_row_evidence_key"] not in existing:
            groups[r["source_sha256"]].append(r)
    for g in groups.values():g.sort(key=lambda x:(int(x["source_pdf_page"]),float(x["OCR_approximate_row_y"])))
    pending=[]
    while groups:
        for k in sorted(list(groups.keys())):
            group=groups[k]
            pending.append(group.pop(0))
            if not group:del groups[k]
    current=pending[:cfg.max_new_rows]
    print("V14_SECOND_OCR_NUMERIC_READY",len(current),
          "COMPLETE_BEFORE",len(existing),"ALL",len(rows),flush=True)
    if not current:return
    model=create_predictor(model_name=MODEL_NAME,model_dir=str(MODEL),device="cpu")
    print("V14_OFFLINE_SECOND_OCR_MODEL_READY",flush=True)
    image_cache={};pdf_cache={};start=time.perf_counter();counts=Counter()
    with JOURNAL.open("a",encoding="utf8",newline="\n") as out:
        for i,r in enumerate(current,1):
            sha,src=r["source_sha256"],r["source_pdf_path"]
            if sha not in pdf_cache:
                if digest(src)!=sha:raise ValueError("Source PDF changed: "+r["source_id"])
                pdf_cache[sha]=True
            jpeg,jhash=r["original_image_path"],r["original_image_sha256"]
            if jpeg not in image_cache:
                if digest(jpeg)!=jhash:raise ValueError("Original source OCR JPEG changed")
                image_cache[jpeg]=Image.open(jpeg).convert("RGB")
            img=image_cache[jpeg]
            key=r["v14_row_evidence_key"]
            rects=json.loads(r["qty_unit_amount_numeric_boxes_json"])
            evidence={}
            for role in ("quantity","unit_price","amount"):
                evidence[role]=infer(model,img,rects[role],key,role)
            outcome={role:compare(r[{
               "quantity":"primary_OCR_quantity",
               "unit_price":"primary_OCR_unit_price",
               "amount":"primary_OCR_amount"}[role]],evidence[role]) for role in evidence}
            allmatch=all(x in ("V5_V6_NUMERIC_EXACT_MATCH","V5_V6_NUMERIC_ROUNDING_MATCH")
                         for x in outcome.values())
            entry=dict(v14_row_evidence_key=key,source_id=r["source_id"],
                source_sha256=sha,source_pdf_page=int(r["source_pdf_page"]),
                original_source_pdf_sha256_verified=True,
                original_source_ocr_jpeg_sha256_verified=True,
                frozen_v14_source_CSV_SHA256=cs,
                PP_OCRv6_model=MODEL_NAME,
                first_OCR_quantity=r["primary_OCR_quantity"],
                first_OCR_rate=r["primary_OCR_unit_price"],
                first_OCR_amount=r["primary_OCR_amount"],
                all_three_independent_numeric_cells_consistent=allmatch,
                independent_numeric_cell_outcomes=outcome,
                independent_OCRv6_cell_evidence=evidence,
                page_has_no_primary_structured_machine_rows=True,
                full_printed_price_row_identity_not_yet_confirmed=True,
                actual_original_PDF_total_priced_row_count_not_proven=True,
                formal_price_acceptance=False)
            out.write(json.dumps(entry,ensure_ascii=False,separators=(",",":"))+"\n")
            out.flush()
            counts["allmatch" if allmatch else "unresolved"]+=1
            if i%10==0:
                print("V14_V6_PROGRESS",i,"/",len(current),
                      "ALL_DONE",len(existing)+i,
                      "matching",counts["allmatch"],"unresolved",counts["unresolved"],
                      "ELAPSED",round(time.perf_counter()-start,1),flush=True)
    latest=dict(utc=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),
        total_derived_primary_OCR_candidates=1063,
        total_checkpoint_rows_now=len(existing)+len(current),
        latest_new=counts["allmatch"]+counts["unresolved"],
        latest_three_numeric_cells_agreed=counts["allmatch"],
        latest_three_numeric_cells_unresolved=counts["unresolved"],
        independent_source_original_line_count_not_yet_verified=True,
        no_original_source_or_machine_or_v9_or_price_registry_writes=True)
    SUMMARY.write_text(json.dumps(latest,ensure_ascii=False,indent=2),encoding="utf8")
    print("RESULT",json.dumps(latest,ensure_ascii=False),flush=True)
if __name__=="__main__":main()

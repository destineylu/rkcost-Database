"""V13 isolated independent PP-OCRv6-medium recognition of 294 V12 held OCR rows.

Runs only with isolated PaddleX 3.7.2 on PYTHONPATH. It uses different
rec model on *original frozen machine page pixels*, source_sha and jpeg_sha
verified. Resumable append-only JSONL; never updates OCR/V9/formal databases.
Produces second-text hypothesis, never corrects/approves a printed price.
"""
from __future__ import annotations
from pathlib import Path
from collections import Counter,defaultdict
from decimal import Decimal
import argparse,csv,hashlib,json,re,sys,time
from PIL import Image
from paddlex import create_predictor

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
SOURCE=QA/"V12-294-HOLD-NAME-UNIT-CODE-OR-PROVENANCE.csv"
OUT=QA/"v13-independent-v6-294"
OUT.mkdir(exist_ok=True)
JOURNAL=OUT/"v13-294-ppocrv6-independent-journal.jsonl"
META=OUT/"v13-294-ppocrv6-summary.json"
PDF_SHA=set();IMAGE_SHA=set()
RECOGNITION_MODEL="PP-OCRv6_medium_rec"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"

def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(1048576),b""):h.update(b)
    return h.hexdigest()
def make_crop(image,rect,delta=(6,5),scale=3):
    l,t,r,b=map(float,rect)
    x0=max(0,int(l)-delta[0]);y0=max(0,int(t)-delta[1])
    x1=min(image.width,int(r)+delta[0]+1)
    y1=min(image.height,int(b)+delta[1]+1)
    if x1<=x0 or y1<=y0:raise ValueError("Invalid source crop")
    base=image.crop((x0,y0,x1,y1))
    cr=base.resize((base.width*scale,base.height*scale),Image.Resampling.LANCZOS)
    return cr,(x0,y0,x1,y1)

def recognition(model,crop,croppath):
    crop.save(croppath,optimize=True)
    out=list(model.predict(input=str(croppath)))
    if len(out)!=1:raise ValueError("V6 single-crop prediction malformed")
    raw=out[0].json
    val=raw.get("res",raw)
    return str(val.get("rec_text","")).strip(),float(val.get("rec_score") or 0)

def nearest_unit_box(r,oldtokens):
    raw_y=float(r["printed_row_baseline_y"])
    header=[t for t in oldtokens if str(t[0]).strip() in ("计量单位","单位")]
    if header:
        h=min(header,key=lambda z:abs(float(z[1][1])-130))
        xc=(float(h[1][0])+float(h[1][2]))/2
    else:xc=580.
    candidates=[]
    for txt,box in oldtokens:
        if not box or len(box)<4:continue
        cx=(float(box[0])+float(box[2]))/2
        cy=(float(box[1])+float(box[3]))/2
        if abs(cy-raw_y)<16 and abs(cx-xc)<55:
            candidates.append((abs(cx-xc)+abs(cy-raw_y),box,str(txt)))
    candidates.sort(key=lambda x:x[0])
    if candidates:
        rect=candidates[0][1]
        return rect,"OLD_OCR_NEAREST_UNIT_COLUMN_TOKEN",candidates[0][2]
    return [xc-17,raw_y-13,xc+17,raw_y+13],"GEOMETRIC_UNIT_COLUMN_CROP_NO_OLD_OCR_TOKEN",""

def classify_code(old,new,score):
    digits=re.findall(r"\d{9,14}",new)
    if not digits:return "V6_NO_RECOGNIZABLE_ITEM_CODE",""
    actual=digits[0]
    if score<.8:return "V6_CODE_LOW_CONFIDENCE",actual
    if len(actual)==12 and len(old)==12 and actual==old:return "INDEPENDENT_12_DIGITS_AGREE",actual
    if actual==old and len(actual)!=12:return "TWO_OCR_AGREE_NONSTANDARD_CODE_LENGTH",actual
    if len(actual)==12 and len(old)<12 and (old in actual or actual.startswith(old[:8])):
        return "V6_12_DIGIT_DIFFERENCE_REQUIRES_SOURCE_IMAGE",actual
    if len(actual)==12 and old==actual:return "INDEPENDENT_12_DIGITS_AGREE",actual
    return "V6_ITEM_CODE_CONFLICT_REQUIRES_SOURCE_IMAGE",actual

def norm_unit(x):
    y=str(x).strip().replace("²","2").replace("³","3")
    xmap={"㎡":"m2","台":"台","项":"项","个":"个","m":"m","m2":"m2","m3":"m3","kg":"kg","套":"套","米":"m",
          "块":"块","盏":"盏","根":"根","樘":"樘","节":"节","组":"组","处":"处","张":"张","片":"片","L":"L","次":"次"}
    return xmap.get(y,y)
def unit_class(old,new,score):
    old_norm=norm_unit(old)
    new_norm=norm_unit(new)
    if score<.8:return "V6_UNIT_LOW_CONFIDENCE"
    if new_norm and old_norm==new_norm:return "TWO_OCR_UNIT_AGREE"
    if new_norm in {"m","m2","m3","kg","台","项","个","套","块","盏","根","樘","节","组","处","张","片","L","次"}:
        return "V6_UNIT_CANDIDATE_OLD_OCR_DISAGREES"
    return "V6_UNIT_UNRESOLVED"

def read_rows():
    with SOURCE.open("r",encoding="utf-8-sig",newline="") as f:rs=list(csv.DictReader(f))
    if len(rs)!=294 or len({r["row_evidence_key"] for r in rs})!=294:
        raise ValueError("Wrong V12 cohort")
    return rs
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--max-new-rows",type=int,default=294)
    args=parser.parse_args()
    if not MODEL.joinpath("inference.yml").is_file():raise RuntimeError("V6 local weights unavailable")
    rows=read_rows()
    previous={}
    if JOURNAL.exists():
        for line in JOURNAL.read_text("utf8").splitlines():
            z=json.loads(line)
            if z["row_evidence_key"] in previous:raise ValueError("Duplicate immutable checkpoint")
            previous[z["row_evidence_key"]]=z
    input_sha=sha(SOURCE)
    if any(x["original_source_cohort_SHA"]!=input_sha for x in previous.values()):
        raise ValueError("Source cohort changed since V6 checkpoints")
    targets=[(i,r) for i,r in enumerate(rows) if r["row_evidence_key"] not in previous]
    if not targets:
        print("ALREADY_DONE",len(previous));return
    print("NEW_ROWS_THIS_RUN",min(args.max_new_rows,len(targets)),
          "OLD_CHECKPOINTED",len(previous),flush=True)
    model=create_predictor(model_name=RECOGNITION_MODEL,model_dir=str(MODEL),device="cpu")
    print("INDEPENDENT_PP_OCRV6_READY",flush=True)
    cache={}
    count=0;start=time.perf_counter()
    with JOURNAL.open("a",encoding="utf8",newline="\n") as out:
        for i,r in targets[:args.max_new_rows]:
            key=r["row_evidence_key"];sid=r["source_id"];pg=int(r["source_pdf_page"])
            pdf,check=r["source_pdf"],r["source_sha256"]
            if check not in PDF_SHA:
                if sha(pdf)!=check:raise ValueError("PDF source fingerprint changed "+sid)
                PDF_SHA.add(check)
            imgpath=r["machine_ocr_image_path"];imageSHA=r["machine_image_expected_sha256"]
            if imgpath not in IMAGE_SHA:
                if sha(imgpath)!=imageSHA:raise ValueError("Source image changed "+sid)
                IMAGE_SHA.add(imgpath)
            if imgpath not in cache:
                image=Image.open(imgpath).convert("RGB")
                ocrpath=None
                # original JSON stored in machine checkpoint by linked image filename;
                # use source sha and page to obtain it; V11 image is immutable.
                cache[imgpath]=[image]
            image=cache[imgpath][0]
            boxes=json.loads(r["printed_cells_ocr_box_json"])
            codeimg,codebox=make_crop(image,boxes["printed_code"],(6,5))
            cp=OUT/(key+"-code.png")
            text_code,score_code=recognition(model,codeimg,cp)
            # Crop unit by its original table column, NOT by a predicted
            # word guessed from project description.
            if imgpath not in cache or len(cache[imgpath])<2:
                import sqlite3
                db=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/machine-drafts.sqlite3"
                with sqlite3.connect("file:"+db.resolve().as_posix()+"?mode=ro",uri=True) as cx:
                    result=cx.execute("SELECT ocr_json FROM machine_page_checkpoint WHERE source_sha256=? AND page_number=?",(check,pg)).fetchone()
                if not result or not Path(result[0]).is_file():raise ValueError("Source OCR provenance missing")
                ocr=json.loads(Path(result[0]).read_text("utf8"))
                cache[imgpath].append(list(zip(ocr["rec_texts"],ocr["rec_boxes"])))
            oldtokens=cache[imgpath][1]
            ub,unitmode,unitoldtxt=nearest_unit_box(r,oldtokens)
            unitimg,unitbox=make_crop(image,ub,(8,7))
            up=OUT/(key+"-unit.png")
            text_unit,score_unit=recognition(model,unitimg,up)
            codegroup,newcode=classify_code(r["printed_item_code"],text_code,score_code)
            unitgroup=unit_class(r["unit_ocr"],text_unit,score_unit)
            entry=dict(row_evidence_key=key,source_id=sid,page=pg,original_source_cohort_SHA=input_sha,
             pdf_sha_verified=True,source_image_sha_verified=True,
             independent_model="PP-OCRv6_medium_rec",different_model_from_full_original_v5=True,
             source_pdf_sha256=check,source_image_sha256=imageSHA,
             old_OCR_item_code=r["printed_item_code"],v6_item_code_original_text=text_code,
             v6_item_code_numeric=newcode,v6_item_code_score=round(score_code,5),
             item_code_agreement=codegroup,code_crop=str(cp),code_crop_SHA=sha(cp),code_crop_source_bbox=codebox,
             old_OCR_unit=r["unit_ocr"],old_reconciled_unit=r["source_bound_unit"],
             v6_unit_text=text_unit,v6_unit_score=round(score_unit,5),unit_agreement=unitgroup,
             unit_crop=str(up),unit_crop_SHA=sha(up),unit_source_bbox=unitbox,
             unit_crop_source_method=unitmode,old_raw_unit_crop_text=unitoldtxt,
             no_original_PDF_visual_human_or_AI_signoff=True,
             no_machine_prices_changed=True,no_V9_or_formal_registry_writes=True)
            out.write(json.dumps(entry,ensure_ascii=False,separators=(",",":"))+"\n")
            out.flush()
            count+=1
            if count%20==0:
                print("V6_ROWS_COMPLETED_THIS_RUN",count,"CHECKPOINT_TOTAL",len(previous)+count,
                      "SECONDS",round(time.perf_counter()-start,1),flush=True)
    print("RUN_COMPLETE",count,"ALL_CHECKPOINTED",len(previous)+count,
          "SECONDS",round(time.perf_counter()-start,1),flush=True)
if __name__=="__main__":main()

"""Original-image grounded triage for the 41 frozen V9 large amount discrepancies.

For each selected draft: recheck source PDF hash, open its OCR-backed
render of the same original page, crop the specific row at high resolution,
save source crop and cryptographic provenance. Only mark as arithmetically
RESOLVED if a *separate printed frequency cell* in the source's original
OCR tokens explains amount, with all OCR indices/bboxes in evidence.

No mutation of main OCR DB/approved prices. Other rows remain unrepaired
pending visual scrutiny; never invent a revised amount.
"""
from __future__ import annotations
import csv,json,re,sqlite3,hashlib
from pathlib import Path
from decimal import Decimal
from contextlib import closing
from collections import Counter
from datetime import datetime,timezone
from PIL import Image,ImageDraw
import pymupdf
from run_pdf_corpus_full import ROOT,DATA,sources,sha256
from v9_bilingual_price_grid import number

BASE=DATA/"machine-all-14265-bulk-20261017"
OUT=DATA/"v9-isolated-audit-20261018"
CAP=OUT/"41-amount-source-row-crops"
DB=BASE/"machine-drafts.sqlite3"
INPUT=sorted(OUT.glob("money-issues-*.csv"))[-1] # latest 41 after explicit frequency audit

def center(tok,idx):
    b=tok["bbox"];return (float(b[idx])+float(b[idx+2]))/2

def verify_frequency_from_ocr(sid,qty,rate,amt,evidence):
    if sid!="F3321":return None
    try:
        d=json.loads(evidence)
        if d.get("method")!="PADDLE_OCR_SPATIAL_HEADER":return None
        headers={h["role"]:h for h in d["column_headers"] if
                 h.get("role") in ("quantity","unit","unit_price","amount")}
        if len(headers)!=4:return None
        head={k:float(v["center_x"]) for k,v in headers.items()}
        if not (head["quantity"]<head["unit"]<head["unit_price"]<head["amount"]):
            return None
        toks=d["row_tokens"]
        def source_token(value,column):
            near=[x for x in toks if str(x["text"]).strip()==str(value).strip() and
                  abs(center(x,0)-head[column])<=31]
            return near[0] if len(near)==1 else None
        q=source_token(qty,"quantity");p=source_token(rate,"unit_price")
        a=source_token(amt,"amount")
        if any(t is None for t in (q,p,a)):return None
        baseline=center(q,1)
        if max(abs(center(x,1)-baseline) for x in (p,a))>21:return None
        frequency=[x for x in toks
                   if head["unit"]+12<center(x,0)<head["unit_price"]-23
                   and abs(center(x,1)-baseline)<18
                   and number(str(x["text"])) is not None]
        if len(frequency)!=1:return None
        f=frequency[0];freq=number(f["text"])
        if freq is None or not (freq>1 and freq<=24 and freq==freq.to_integral_value()):
            return None
        nq,np,na=number(qty),number(rate),number(amt)
        if None in (nq,np,na) or abs(nq*freq*np-na)>Decimal(".01"):
            return None
        return dict(formula="quantity x printed frequency x printed price",
            printed_frequency=str(freq),
            printed_frequency_ocr_index=f["ocr_box_index"],
            frequency_ocr_bbox=f["bbox"],
            quantity_ocr_index=q["ocr_box_index"],
            rate_ocr_index=p["ocr_box_index"],
            amount_ocr_index=a["ocr_box_index"],
            printed_equipment_unit_column_center=head["unit"],
            printed_frequency_is_separate_ocr_cell=True,
            arithmetic_check="PASS_ALL_PRINTED_FACTORS",
            no_amount_correction_inferred=True)
    except (TypeError,ValueError,KeyError,IndexError):
        return None

def row_crop(evidence,original_sid,page,dst):
    try:
        d=json.loads(evidence)
        im=Path(d.get("image_path") or "")
        expected=d.get("image_sha256")
        if not im.is_file() or not expected or sha256(im)!=expected:
            return None, "NO_VERIFIED_SOURCE_IMAGE"
        box=d.get("row_bbox")
        if not isinstance(box,(list,tuple)) or len(box)<4:
            return None,"ROW_BBOX_MISSING"
        with Image.open(im) as source:
            w,h=source.size
            x0,y0,x1,y1=map(float,box)
            crop=source.crop((max(0,int(min(x0,80)-30)),
                               max(0,int(y0-37)),
                               min(w,int(max(x1,w-85)+30)),
                               min(h,int(y1+37))))
            if crop.width<80 or crop.height<20:
                return None,"CROP_TOO_SMALL"
            crop.save(dst,quality=91,optimize=True)
            return dict(source_image=str(im),source_image_sha256=expected,
                original_source_crop=str(dst),crop_sha256=sha256(dst),
                source_row_bbox=list(box),image_size=[w,h],
                crop_size=list(crop.size)),None
    except (OSError,ValueError) as exc:
        return None,type(exc).__name__

def native_pdf_row_crop(source_pdf,page_number,evidence,dst):
    """Render a direct source PDF row when an OCR JPEG was not retained."""
    try:
        d=json.loads(evidence)
        box=d.get("row_bbox")
        if not isinstance(box,(list,tuple)) or len(box)<4:
            return None,"NO_ORIGINAL_NATIVE_ROW_BOUNDARY"
        with pymupdf.open(source_pdf) as pdf:
            pg=pdf[page_number-1]
            raw=pymupdf.Rect(*map(float,box))
            crop=pymupdf.Rect(max(0,raw.x0-32),max(0,raw.y0-23),
                              min(pg.rect.width,raw.x1+32),
                              min(pg.rect.height,raw.y1+23))
            if crop.is_empty:return None,"NATIVE_ROW_CROP_EMPTY"
            image=pg.get_pixmap(matrix=pymupdf.Matrix(2,2),
                                clip=crop,alpha=False)
            image.save(str(dst),jpg_quality=90)
        return dict(source_image=str(source_pdf),source_image_sha256=sha256(source_pdf),
                original_source_crop=str(dst),crop_sha256=sha256(dst),
                source_row_bbox=list(box),image_size="NATIVE_PDF",
                crop_size=[image.width,image.height]),None
    except (OSError,ValueError) as exc:
        return None,type(exc).__name__

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    CAP.mkdir(parents=True,exist_ok=True)
    with INPUT.open(encoding="utf-8-sig",newline="") as f:
        frozen=[r for r in csv.DictReader(f) if r["kind"]=="PRICE_ROW_MISMATCH_LARGE"]
    if len(frozen)!=41:raise RuntimeError(f"Frozen prior 41 changed! now {len(frozen)}")
    indexed=sources()
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",
                                 uri=True,timeout=30)) as db:
        source={r[0]:r for r in db.execute("""select draft_id,source_id,page_number,quantity,
              unit_price,amount,evidence_json,source_sha256,arithmetic_status
              from machine_row_drafts""")}
    verified_hashes=set()
    output=[]
    for ordinal,issue in enumerate(frozen,1):
        draft=issue["draft_id"]
        if draft not in source:raise RuntimeError("Existing anomaly draft changed "+draft)
        id,sid,page,q,p,a,ev,sha,status=source[draft]
        if (sid!=issue["source_id"] or str(page)!=issue["page"] or
            q!=issue["quantity"] or p!=issue["unit_price"] or a!=issue["printed_amount"]):
            raise RuntimeError("Frozen and current row mismatch "+draft)
        src=indexed[sha]
        if sha not in verified_hashes:
            original=ROOT/src["rel"]
            if sha256(original)!=sha:raise RuntimeError("Original PDF source changed!")
            with pymupdf.open(original) as pdf:
                if int(page)>len(pdf):raise RuntimeError("PDF page missing")
            verified_hashes.add(sha)
        out=CAP/f"anomaly-{ordinal:02d}-{sid}-p{page}.jpg"
        crop,error=row_crop(ev,sid,page,out)
        if crop is None:
            crop,error=native_pdf_row_crop(ROOT/src["rel"],int(page),ev,out)
        freq=verify_frequency_from_ocr(sid,q,p,a,ev)
        if freq:
            classif="SOURCE_PRINTED_FREQUENCY_ARITHMETIC_MATCH"
        elif crop:
            classif="SOURCE_ROW_IMAGE_SAVED_REQUIRES_VISUAL_CELL_REVIEW"
        else:
            classif="SOURCE_IMAGE_CROP_UNAVAILABLE_REQUIRES_REVIEW"
        output.append(dict(index=ordinal,draft_id=draft,source_id=sid,page=page,
           source_pdf_sha256=sha,source_pdf=str(ROOT/src["rel"]),
           quantity=q,unit_price=p,machine_amount=a,
           simple_amount_delta=issue["delta_amount"],
           risk_class=classif,
           source_crop=crop,source_crop_error=error,
           source_printed_frequency_evidence=freq,
           changed_machine_price=False,
           human_engineer_signoff=False))
    stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    result=OUT/f"v9-41-large-amount-source-review-{stamp}.json"
    result.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf8")
    flat=[dict(index=x["index"],source_id=x["source_id"],page=x["page"],
         draft_id=x["draft_id"],quantity=x["quantity"],unit_price=x["unit_price"],
         recorded_amount=x["machine_amount"],simple_delta=x["simple_amount_delta"],
         risk_class=x["risk_class"],
         printed_frequency=x["source_printed_frequency_evidence"]["printed_frequency"]
            if x["source_printed_frequency_evidence"] else "",
         crop=x["source_crop"]["original_source_crop"] if x["source_crop"] else "",
         corrected_amount="",source_review="PENDING_OR_EVIDENCE_CROSSCHECK_ONLY",
         formal_approval="NO") for x in output]
    csvfile=OUT/f"v9-41-large-amount-source-review-{stamp}.csv"
    with csvfile.open("x",encoding="utf-8-sig",newline="") as f:
        wr=csv.DictWriter(f,fieldnames=list(flat[0]));wr.writeheader();wr.writerows(flat)
    totals=Counter(x["risk_class"] for x in output)
    summary=dict(generated_utc=datetime.now(timezone.utc).isoformat(),
        initial_frozen_large_amount_discrepancies=41,
        reviewed_source_sha_count=len(verified_hashes),
        source_row_images_created=sum(x["source_crop"] is not None for x in output),
        classifications=dict(totals),independent_amounts_corrected=0,
        source_printed_frequency_n=sum(x["source_printed_frequency_evidence"] is not None
                                       for x in output),
        human_engineer_signoff=0,machine_db_unchanged=True,
        outputs=dict(full_json=str(result),review_queue_csv=str(csvfile),
                     per_row_source_images=str(CAP)))
    (OUT/"latest-41-source-review.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

"""Full-corpus PDF page processor: native tables + lazy PP-OCRv6 fallback.

Scope: all distinct SHA PDFs in source-checkpoint.csv (not the 689-page queue).
Machine-only, reviewable SQLite; NEVER alters approved prices/registry/candidates.
One page is committed atomically. Resume skips completed SHA+page.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import statistics
from pathlib import Path
import sqlite3
import sys
import time

import pymupdf

from pdf_field_binding import records_for_table, number, UNIT_RE
from pdf_ocr_table import reconstruct as reconstruct_ocr

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data"/"pdf-corpus-full-completion-01"
SOURCE_LIST=DATA/"source-checkpoint.csv"
DEFAULT_OUT=DATA/"full-corpus-machine-01"
OLD_OCR=DATA/"execute-batch-01"
PROTECTED=[DATA/"batch-runner-100-01", DATA/"production", DATA/"field-binding-qa-01",
           ROOT/"runtime"/"registry",ROOT/"runtime"/"workbench-demo",
           DATA/"execute-batch-01"]
TERMINAL={"STRUCTURED","REVIEW_REQUIRED","NO_TEXT"}
ENGINE=None


def sha256(path: Path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()


def safe_source(rel: str):
    p=(ROOT/rel).resolve()
    try:p.relative_to(ROOT.resolve())
    except ValueError:raise ValueError("OUTSIDE_SOURCE_ROOT")
    return p


def sources():
    with SOURCE_LIST.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    # Preserve the aliases for 1444 occurrences while scheduling once/SHA.
    unique={}
    for entry in rows:
        key=entry["source_sha256"].lower().strip()
        if not key or len(key)!=64:raise ValueError("bad manifest source SHA")
        if key not in unique:
            unique[key]={"sha":key,"id":entry["source_id"],
                         "rel":entry["source_path"],
                         "count":int(entry.get("page_count") or 0),
                         "role":entry.get("document_role"),
                         "aliases":[entry["source_id"]]}
        else:
            unique[key]["aliases"].append(entry["source_id"])
    return unique


def quote_priority(source):
    """Rank by PDF filename only, not arbitrary folder names.

    This is work-order preference, not a trust/approval/price-quality score.
    """
    name=Path(source["rel"]).stem
    if any(t in name for t in ("报价单","报价清单","分部分项工程量清单","投标报价","合同清单")):
        return (0,name,source["sha"])
    if any(t in name for t in ("清单","询价","价格表","综合单价","报价")):
        return (1,name,source["sha"])
    if any(t in name for t in ("预算书","结算书","结算清单","审定表")):
        return (2,name,source["sha"])
    if any(t in name for t in ("合同","协议","检测","图纸","计算书","报告")):
        return (4,name,source["sha"])
    return (3,name,source["sha"])


def effective_mode(requested_mode, previous_method, reprocess):
    """Reprocessing an OCR checkpoint keeps OCR, unless user explicitly overrides."""
    if reprocess and requested_mode=="auto" and (previous_method or "").startswith("OCR:"):
        return "ocr"
    return requested_mode


def effective_rotation(requested_rotation, previous_method, reprocess):
    """Retain a previously confirmed source orientation during cached replay."""
    if requested_rotation or not reprocess:
        return requested_rotation
    match=re.search(r"ROTATED_CW(90|180|270)", previous_method or "")
    return int(match.group(1)) if match else 0


def old_cache():
    p=OLD_OCR/"page-results.json"
    if not p.exists():return {}
    entries=json.loads(p.read_text(encoding="utf8"))
    cache={}
    for r in entries:
        if r.get("ocr_status")!="SUCCESS":continue
        img=Path(r.get("image_path",""))
        ocr=Path(r.get("ocr_json",""))
        if not img.is_file() or not ocr.is_file():continue
        # Relative paths resolve from project root rather than current shell cwd.
        cache[(r["source_id"],int(r["page_number"]))]=(img,ocr,r.get("source_sha256"))
    return cache


def init_db(path):
    c=sqlite3.connect(str(path))
    c.execute("pragma foreign_keys=ON")
    c.execute("pragma journal_mode=DELETE")
    c.execute("""create table if not exists source_documents(
       sha text primary key, primary_source_id text not null, source_path text not null,
       page_count integer not null, document_role text, aliases_json text not null,
       updated_at text default current_timestamp)""")
    columns={r[1] for r in c.execute("pragma table_info(source_documents)") }
    if "source_status" not in columns:
        c.execute("alter table source_documents add column source_status text not null default 'PENDING'")
    c.execute("""create table if not exists machine_page_checkpoint(
       page_key text primary key, source_sha256 text not null, source_id text not null,
       page_number integer not null, status text not null, method text,
       native_text_chars integer, image_path text, image_sha256 text, ocr_json text,
       draft_count integer not null default 0, review_reason text, error text,
       attempts integer not null default 0, elapsed_ms integer,
       updated_at text default current_timestamp)""")
    c.execute("""create table if not exists machine_row_drafts(
       draft_id text primary key, page_key text not null, source_sha256 text not null,
       source_id text not null, page_number integer not null, row_index integer not null,
       group_index integer not null, item_name text, project_feature text,
       unit text, quantity text, unit_price text, amount text,
       arithmetic_status text, draft_status text not null,
       review_status text not null, evidence_json text not null,
       foreign key(page_key) references machine_page_checkpoint(page_key))""")
    c.execute("create index if not exists machine_page_by_sha on machine_page_checkpoint(source_sha256,page_number)")
    c.execute("create index if not exists machine_rows_by_page on machine_row_drafts(page_key)")
    c.commit()
    return c


def get_engine():
    """Use the installed PaddleX-supported local OCR models, without downloads.

    This machine has v6 medium model files, but its PaddleX 3.1.3 rejects the
    v6 model architecture. v5 server models are also cached and load locally.
    """
    global ENGINE
    if ENGINE is None:
        from pdf_cuda_runtime import prepare
        cuda_device=prepare()
        from paddleocr import PaddleOCR
        folder=Path.home()/".paddlex"/"official_models"
        det=folder/"PP-OCRv5_server_det"
        rec=folder/"PP-OCRv5_server_rec"
        if not (det/"inference.yml").is_file() or not (rec/"inference.yml").is_file():
            raise RuntimeError("LOCAL_PPOCR_V5_MODELS_UNAVAILABLE_NO_DOWNLOAD")
        ENGINE=PaddleOCR(
            text_detection_model_name="PP-OCRv5_server_det",
            text_recognition_model_name="PP-OCRv5_server_rec",
            text_detection_model_dir=str(det),
            text_recognition_model_dir=str(rec),
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, device="gpu:0", cpu_threads=2)
    return ENGINE


def cached_ocr(source, page_no, cache):
    key=(source["id"],page_no)
    pair=cache.get(key)
    if pair and (not pair[2] or pair[2]==source["sha"]):
        return pair[0],pair[1], "OLD_24_PAGE_OCR_CACHE"
    return None


def run_ocr(source, page_no, doc, outdir, cache, *, scale=2.0, rotation=0):
    if rotation:
        if rotation not in (90,180,270):
            raise ValueError("INVALID_OCR_ROTATION")
        from PIL import Image
        import numpy as np
        evidence_dir=outdir/"qa-reports"/"rotated-ocr"
        evidence_dir.mkdir(parents=True,exist_ok=True)
        stem=f"{source['id']}-p{page_no}-rotated-cw{rotation}"
        img=evidence_dir/(stem+".jpg")
        dst=evidence_dir/(stem+".json")
        if not img.is_file():
            pix=doc[page_no-1].get_pixmap(matrix=pymupdf.Matrix(scale,scale),alpha=False)
            im=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
            tmp=img.with_suffix(".tmp.jpg")
            im.rotate(-rotation,expand=True).save(tmp,quality=90)
            os.replace(tmp,img)
        if not dst.is_file():
            arr=np.asarray(Image.open(img).convert("RGB"))[:,:,::-1].copy()
            result=list(get_engine().predict(arr))
            if len(result)!=1:raise RuntimeError("ROTATED_OCR_PREDICTION_COUNT")
            tmp=dst.with_name(dst.stem+".tmp.json")
            result[0].save_to_json(str(tmp))
            if not tmp.is_file():raise RuntimeError("ROTATED_OCR_JSON_NOT_SAVED")
            os.replace(tmp,dst)
            return img,dst,f"FRESH_GPU_ROTATED_CW{rotation}_PPOCR_V5_SERVER"
        return img,dst,f"ROTATED_CW{rotation}_OCR_CACHE"
    cached=cached_ocr(source,page_no,cache)
    if cached:return cached
    stem=f"{source['sha'][:20]}-p{page_no:05d}"
    ocr_dir=outdir/"ocr-json"
    render_dir=outdir/"rendered"
    dest=ocr_dir/f"{stem}.json"
    image=render_dir/f"{stem}.jpg"
    if dest.is_file() and image.is_file():
        return image,dest,"CURRENT_OCR_CACHE"
    from PIL import Image
    import numpy as np
    render_dir.mkdir(parents=True,exist_ok=True)
    ocr_dir.mkdir(parents=True,exist_ok=True)
    if not image.is_file():
        pix=doc[page_no-1].get_pixmap(matrix=pymupdf.Matrix(scale,scale),alpha=False)
        im=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
        tmp=image.with_suffix(".tmp.jpg")
        im.save(tmp,format="JPEG",quality=88)
        os.replace(tmp,image)
    im=Image.open(image).convert("RGB")
    # Existing PP-OCRv6 batch used BGR numpy arrays.
    pixels=np.asarray(im)[:,:,::-1].copy()
    predictions=list(get_engine().predict(pixels))
    if len(predictions)!=1:
        raise RuntimeError(f"OCR_PREDICTION_COUNT:{len(predictions)}")
    temp=dest.with_name(dest.stem+".tmp.json")
    predictions[0].save_to_json(str(temp))
    if not temp.is_file():
        raise RuntimeError("OCR_JSON_NOT_SAVED")
    os.replace(temp,dest)
    return image,dest,"FRESH_GPU_PPOCR_V5_SERVER"


def native_records(page):
    output=[]
    tables=page.find_tables()
    for ti,tab in enumerate(tables.tables):
        bounding=[list(x.bbox) for x in tab.rows]
        found,issues=records_for_table(tab.extract(),table_index=ti,
                                        bbox=list(tab.bbox),row_bboxes=bounding)
        for entry in found:
            entry["evidence"].update(method="PYMUPDF_PRINTED_HEADER",source_type="NATIVE",
                                     visual_verified=False,field_binding_verified=False)
        output.extend(found)
    return output


def has_minimum_price_fields(record):
    """Structural page gate, NOT price approval.

    Incomplete/MISMATCH/ambiguous rows remain stored, but a page with no
    actual item + real unit + numeric qty + price/amount is not 'STRUCTURED'.
    """
    name=(record.get("item_name") or "").strip()
    unit=(record.get("unit") or "").strip()
    evidence=record.get("evidence") or {}
    if not name or not unit or not (UNIT_RE.fullmatch(unit) or unit=="元"):
        return False
    if number(record.get("quantity")) is None:
        return False
    if number(record.get("unit_price")) is None and number(record.get("amount")) is None:
        return False
    if evidence.get("context_known") is False:
        return False
    return True


def scored_orientation_candidate(payload):
    """Only printed, internally consistent row evidence can support auto-rotation.

    Not a visual approval or confidence about source price correctness.
    """
    rows,notes=reconstruct_ocr(payload)
    valid=[r for r in rows if has_minimum_price_fields(r)]
    pass_count=sum(r["arithmetic_status"]=="PASS" for r in valid)
    # A densely printed annual 3-factor tariff is *not* an ordinary
    # quantity*unit-price schedule. Nevertheless, when exactly 15 distinct
    # printed ordinal rows and ALL 15 independent factor equations plus
    # the source subtotal agree, their unique orientation has strong
    # evidence. Count for orientation ONLY; never promote to STRUCTURED.
    triple=[r for r in rows if
        r.get("evidence",{}).get("record_type")=="ROTATED_15_ROW_ANNUAL_SERVICE_MULTIFACTOR"
        and r.get("evidence",{}).get("independent_source_multifactor_arithmetic")=="PASS"
        and r.get("evidence",{}).get("print_total_validation")=="PASS"]
    if len(rows)==len(triple)==15:
        return (15,15),rows,notes
    return (pass_count, len(valid)),rows,notes


def choose_orientation_candidate(candidates):
    """Return (rotation, reason) or (None, reason), conservative and deterministic.

    candidates: mapping angle -> (pass_count, minimum_field_rows).
    Prefer unrotated on ties; require at least two arithmetic-confirmed rows
    before inferring a nonzero orientation from OCR content alone.
    """
    if not candidates:return None,"NO_CANDIDATES"
    best=max(candidates,key=lambda a:(candidates[a][0],candidates[a][1],a==0))
    top=candidates[best]
    other=max((score for k,score in candidates.items() if k!=best),default=(0,0))
    if best and top[0]>=2 and top[0]>other[0] and top[1]>=2:
        return best,"PRINTED_COLUMNS_AND_ARITHMETIC_UNIQUE_WINNER"
    return (0,"KEEP_ORIGINAL_NO_UNAMBIGUOUS_STRONG_ROTATED_WINNER")


# Isolated fast-first variant, does NOT modify the frozen baseline parser.
# A high-confidence upright OCR pass on low-price-risk documents may defer
# only the EXPENSIVE 90/270 reruns. The entire source page and OCR evidence
# remain available for an audited second orientation pass.
FAST_FIRST_VERSION = "orientation-fastfirst-01"
FAST_FIRST_PRICE_TERMS = re.compile(
    r"单价|综合单价|合价|金额|总价|报价|清单|工程量|数量|价款|预算|"
    r"unit\s*price|amt\.?\s*rmb|amount|quotation|price|sub.?total|"
    r"bill\s+of\s+quantities|\bqty\b|\brmb\b|\bcost\b",
    re.IGNORECASE)
FAST_FIRST_TITLE_TERMS = re.compile(
    r"报价|价格|清单|预算|结算|询价|价目|计价|造价|工程量|"
    r"quotation|invoice|bill of quantities|price|boq|estimate|cost",
    re.IGNORECASE)

def orientation_fastfirst_defer(source,payload):
    """Conservative deferral only; does not certify 'no price'.

    All earlier 29 real rotated-page winners must remain on full rotation.
    """
    filename=Path(source["rel"]).name
    if quote_priority(source)[0]<3 or FAST_FIRST_TITLE_TERMS.search(filename):
        return False
    texts=payload.get("rec_texts") or []
    scores=payload.get("rec_scores") or []
    if (not isinstance(texts,list) or not isinstance(scores,list) or
            len(texts)<20 or len(scores)<20):
        return False
    valid_scores=[float(s) for s in scores if isinstance(s,(int,float))]
    if len(valid_scores)<20 or statistics.median(valid_scores)<0.95:
        return False
    if FAST_FIRST_PRICE_TERMS.search(" ".join(t for t in texts if isinstance(t,str))):
        return False
    return True


def run_page(source,page_no,outdir,cache,mode,scale, doc_cache, *,
             ocr_on_unmatched=False,rotation=0,auto_orient=False,
             previous_page_ocr=None):
    start=time.monotonic()
    path=safe_source(source["rel"])
    if not path.is_file():
        raise FileNotFoundError("SOURCE_NOT_FOUND:"+source["rel"])
    if source["sha"] not in doc_cache:
        real_sha=sha256(path)
        if real_sha!=source["sha"]:
            raise ValueError("SOURCE_SHA_MISMATCH")
        doc_cache.add(source["sha"])
    with pymupdf.open(path) as doc:
        if page_no<1 or page_no>len(doc):
            raise IndexError(f"PAGE_OUT_OF_RANGE:{page_no}/{len(doc)}")
        page=doc[page_no-1]
        native_txt=page.get_text("text")
        records=[]
        method="NATIVE"
        ocr_path=None
        image_path=None
        image_sha=None
        reasons=[]
        if mode!="ocr":
            records=native_records(page)
        price_signals = (("单价" in native_txt or "综合单价" in native_txt) and
                         any(t in native_txt for t in ("数量","工程量","总价","合价","金额")))
        needs_ocr=(mode=="ocr" or (mode=="auto" and not records and
                   (ocr_on_unmatched or len(native_txt.strip())<60 or price_signals)))
        if needs_ocr:
            img,ocr_file,origin=run_ocr(source,page_no,doc,outdir,cache,scale=scale,rotation=rotation)
            image_path=str(img);ocr_path=str(ocr_file);image_sha=sha256(img)
            payload=json.loads(ocr_file.read_text(encoding="utf8"))
            records,ocr_review=reconstruct_ocr(payload,image_path=img,image_sha256=image_sha)
            reasons.extend(ocr_review)
            method="OCR:"+origin
            # A continuation sheet may print its multifactored service
            # headings only on the immediately preceding source PDF page.
            # The caller supplies a persisted previous-page OCR path from
            # the *same SHA source*, never an arbitrary external page.
            if not records and page_no>1 and previous_page_ocr:
                prior=Path(previous_page_ocr)
                if prior.is_file():
                    from pdf_ocr_v5_specialized import annual_service_multifactor
                    previous_payload=json.loads(prior.read_text(encoding="utf8"))
                    continued,review=annual_service_multifactor(
                        payload,header_ocr=previous_payload,
                        image_path=img,image_sha256=image_sha)
                    if continued:
                        previous_hash=sha256(prior)
                        for detail in continued:
                            detail["evidence"].update(
                                prior_same_source_page_number=page_no-1,
                                prior_page_ocr_json=str(prior),
                                prior_page_ocr_sha256=previous_hash,
                                continuation_header_inherited_not_guessed=True)
                        records=continued
                        reasons.extend(review)
                        reasons.append("SOURCE_PREVIOUS_PAGE_HEADER_VERIFIED")
            # Only run in opt-in auto mode on unrotated, unbound scanned pages.
            # Fast-first defers expensive rotations only for a conservative
            # high-confidence upright scan with no detectable price signal.
            eligible_rotate=(auto_orient and rotation==0 and
                              not any(has_minimum_price_fields(r) for r in records))
            defer_rotation=(eligible_rotate and orientation_fastfirst_defer(source,payload))
            if defer_rotation:
                reasons.append(dict(reason="ROTATION_DEFERRED_FAST_FIRST_UNVERIFIED",
                    version=FAST_FIRST_VERSION,source_sha256=source["sha"],
                    no_price_content_proven=False,
                    reorient_on_visual_risk=True,
                    first_ocr_json=str(ocr_file),
                    first_ocr_json_sha256=sha256(ocr_file)))
            if eligible_rotate and not defer_rotation:
                original_score,_,_=scored_orientation_candidate(payload)
                candidate_scores={0:original_score}
                alternate={}
                for angle in (90,270):
                    rimg,rfile,rorigin=run_ocr(source,page_no,doc,outdir,cache,
                                               scale=scale,rotation=angle)
                    rpayload=json.loads(rfile.read_text(encoding="utf8"))
                    candidate_scores[angle],newrows,newreview=scored_orientation_candidate(rpayload)
                    alternate[angle]=(rimg,rfile,rorigin,newrows,newreview)
                winner,why=choose_orientation_candidate(candidate_scores)
                reasons.append({"auto_orientation_reason":why,
                                "candidate_scores":{str(k):list(v)
                                                    for k,v in candidate_scores.items()}})
                if winner in alternate:
                    rotation=winner
                    img,ocr_file,origin,records,ocr_review=alternate[winner]
                    image_path=str(img);ocr_path=str(ocr_file);image_sha=sha256(img)
                    # Candidate row metadata needs to match the selected image.
                    for row in records:
                        row["evidence"].update(
                            image_path=image_path,image_sha256=image_sha)
                    method="OCR:"+origin
                    reasons.extend(ocr_review)
                    reasons.append("AUTO_OCR_ORIENTATION_SELECTED_CW"+str(winner))
                elif winner==0:
                    reasons.append("AUTO_OCR_ORIENTATION_NO_OVERRIDE")
        elif not records:
            reasons.append("NATIVE_TEXT_NO_RELIABLE_COST_TABLE")
        for entry in records:
            entry["evidence"].update(
                source_sha256=source["sha"],source_id=source["id"],
                source_path=source["rel"],page_number=page_no,
                image_path=image_path,image_sha256=image_sha,
                ocr_json=ocr_path,OCR_used=needs_ocr,
                ocr_model=(origin if needs_ocr else None),
                ocr_rotation_degrees_clockwise=rotation)
            # OCR requires a dedicated visual check even if arithmetic passes.
            if needs_ocr:entry["binding_status"]="REVIEW_REQUIRED"
        if records and any(has_minimum_price_fields(entry) for entry in records):
            status="STRUCTURED"
        elif records:
            status="REVIEW_REQUIRED"
            reasons.append("ROW_DRAFTS_WITHOUT_MINIMUM_SEMANTIC_PRICE_FIELDS")
        else:
            status=("NO_TEXT" if not native_txt.strip() and
                    needs_ocr and "OCR_EMPTY_TEXT_OR_BOXES" in reasons else
                    "REVIEW_REQUIRED")
        return dict(status=status,method=method,native_text_chars=len(native_txt),
                    rows=records,review_reason=json.dumps(reasons,ensure_ascii=False) if reasons else None,
                    image_path=image_path,image_sha256=image_sha,ocr_json=ocr_path,
                    elapsed_ms=round((time.monotonic()-start)*1000))


def store_page(conn,source,page,info,attempts):
    key=f"{source['sha']}:{page}"
    # Existing OCR JSON never changes during QA review. A generic page
    # reprocess must not silently erase source-image-assisted corrections.
    for raw, in conn.execute("select evidence_json from machine_row_drafts where page_key=?",(key,)):
        if '"qa_visual_source_correction"' in raw:
            raise RuntimeError(
                "QA_SOURCE_IMAGE_CORRECTION_PROTECTED: an audited machine "
                "correction exists. Back it up and use the explicit three-"
                "exception QA replay/reconciliation workflow before reprocess.")
    with conn:
        conn.execute("""insert into machine_page_checkpoint(
            page_key,source_sha256,source_id,page_number,status,method,
            native_text_chars,image_path,image_sha256,ocr_json,draft_count,
            review_reason,error,attempts,elapsed_ms,updated_at)
            values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,current_timestamp)
            on conflict(page_key) do update set
             status=excluded.status,method=excluded.method,
             native_text_chars=excluded.native_text_chars,
             image_path=excluded.image_path,image_sha256=excluded.image_sha256,
             ocr_json=excluded.ocr_json,draft_count=excluded.draft_count,
             review_reason=excluded.review_reason,error=excluded.error,
             attempts=excluded.attempts,elapsed_ms=excluded.elapsed_ms,
             updated_at=current_timestamp""",
            (key,source["sha"],source["id"],page,info["status"],info.get("method"),
             info.get("native_text_chars"),info.get("image_path"),info.get("image_sha256"),
             info.get("ocr_json"),len(info.get("rows",[])),info.get("review_reason"),
             info.get("error"),attempts,info.get("elapsed_ms")))
        conn.execute("delete from machine_row_drafts where page_key=?",(key,))
        for entry in info.get("rows",[]):
            evid=entry["evidence"]
            ti=evid.get("table_index",0)
            ri=entry["row_index"];gi=entry["group_index"]
            method=evid.get("source_type","OCR")
            did=f"{source['sha'][:24]}-p{page:05d}-{method}-t{ti}-r{ri}-g{gi}"
            evid["draft_id"]=did
            status=entry["binding_status"]
            conn.execute("""insert into machine_row_drafts(
              draft_id,page_key,source_sha256,source_id,page_number,row_index,group_index,
              item_name,project_feature,unit,quantity,unit_price,amount,
              arithmetic_status,draft_status,review_status,evidence_json)
              values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
             (did,key,source["sha"],source["id"],page,ri,gi,entry["item_name"],
              entry.get("project_feature"),entry.get("unit"),entry.get("quantity"),
              entry.get("unit_price"),entry.get("amount"),entry["arithmetic_status"],
              "MACHINE_DRAFT",status,json.dumps(evid,ensure_ascii=False)))


def verified_page_selection(path,source_index):
    """Load a precommitted 100-page blind selection, with SHA256 seal.

    The frozen selection is evaluated independently of current machine
    extraction. Never derive "blind" test pages after seeing their outputs.
    """
    p=Path(path).resolve()
    sidecar=p.with_name("selection.sha256")
    if not p.is_file() or not sidecar.is_file():
        raise ValueError("FROZEN_SELECTION_OR_SHA256_SEAL_MISSING")
    expected=sidecar.read_text(encoding="utf8").split()[0]
    if hashlib.sha256(p.read_bytes()).hexdigest()!=expected:
        raise ValueError("FROZEN_SELECTION_SHA256_MISMATCH")
    obj=json.loads(p.read_text(encoding="utf8"))
    if obj.get("format")!="pdf-corpus-frozen-100-v1" or obj.get("expected_page_count")!=100:
        raise ValueError("INVALID_FROZEN_SELECTION_FORMAT")
    if len(obj.get("rows",[]))!=100:raise ValueError("FROZEN_SELECTION_NOT_100_PAGES")
    by_sha={s["sha"]:s for s in source_index.values()}
    allowed=set()
    for item in obj["rows"]:
        sha=item.get("source_sha256")
        source=by_sha.get(sha)
        if not source or (source["id"]!=item.get("source_id") or
                         source["rel"]!=item.get("source_path") or
                         source["count"]!=item.get("source_page_count")):
            raise ValueError("FROZEN_SELECTION_SOURCE_MISMATCH")
        page=item.get("page_number")
        if not isinstance(page,int) or not 1<=page<=source["count"]:
            raise ValueError("FROZEN_SELECTION_INVALID_PAGE")
        key=f"{sha}:{page}"
        if key in allowed:raise ValueError("FROZEN_SELECTION_DUPLICATE_PAGE")
        allowed.add(key)
    return allowed


def main(argv=None):
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-pages",type=int,default=100,
                    help="Number of unprocessed pages to attempt per invocation; 0 means all remaining")
    ap.add_argument("--resume",action="store_true",help="Skip previous successful machine page attempts")
    ap.add_argument("--only-source",action="append",default=[],help="Source ID filters for testing")
    ap.add_argument("--only-page",type=int,help="Single 1-based page for filtered smoke tests")
    ap.add_argument("--priority",choices=("manifest","price-first"),default="manifest",
                    help="price-first orders PDFs by quote/BOQ filename, preserving SHA/page IDs")
    ap.add_argument("--max-pages-per-document",type=int,default=0,
                    help="Pilot diversity cap; 0 means no per-document page limit")
    ap.add_argument("--fresh-sources-only",action="store_true",
                    help="Pilot QA: skip whole PDFs if any page already has a checkpoint")
    ap.add_argument("--selection-manifest",type=Path,
                    help="SHA-sealed frozen 100-page blind cohort; process exactly those pages")
    ap.add_argument("--mode",choices=("auto","native","ocr"),default="auto",
                    help="auto: use native tables; otherwise OCR when native text is absent (<60 chars)")
    ap.add_argument("--output-dir",type=Path,default=DEFAULT_OUT)
    ap.add_argument("--ocr-scale",type=float,default=2.0)
    ap.add_argument("--ocr-rotation",type=int,choices=(0,90,180,270),default=0,
                    help="Explicit clockwise rotation for ONE selected source/page; no silent auto rotation")
    ap.add_argument("--auto-orient",action="store_true",
                    help="Opt-in OCR comparison of both 90 and 270 degree rotations on unbound scanned pages; expensive")
    ap.add_argument("--ocr-on-unmatched",action="store_true",
                    help="OCR any page with no reliable native table, even if text exists (slow)")
    ap.add_argument("--retry-errors",action="store_true",help="Retry pages previously marked ERROR")
    ap.add_argument("--reprocess",action="store_true",
                    help="Rebind completed pages with current parser; cached OCR reused")
    args=ap.parse_args(argv)
    if args.ocr_rotation and (len(args.only_source)!=1 or args.only_page is None):
        ap.error("--ocr-rotation requires exactly one --only-source and --only-page")
    if args.selection_manifest and (args.only_source or args.only_page or
                                    args.fresh_sources_only or args.max_pages_per_document):
        ap.error("--selection-manifest cannot combine with live filtering or fresh-sources-only")
    if args.max_pages<0:ap.error("max pages must be nonnegative")
    if args.max_pages_per_document<0:ap.error("max pages per document must be nonnegative")
    if args.ocr_scale<1.0 or args.ocr_scale>3.5:ap.error("OCR scale must be within 1..3.5")
    outdir=args.output_dir.resolve()
    for forbidden in PROTECTED:
        base=forbidden.resolve()
        if outdir==base or base in outdir.parents:
            ap.error("Do not write to any existing protected production/QA/registry directories")
    if outdir==DATA.resolve() or DATA.resolve() not in outdir.parents:
        ap.error("Output must be a new isolated subdirectory under data/pdf-corpus-full-completion-01")
    outdir.mkdir(parents=True,exist_ok=True)
    conn=init_db(outdir/"machine-drafts.sqlite3")
    source_index=sources()
    allowed_page_keys=(verified_page_selection(args.selection_manifest,source_index)
                       if args.selection_manifest else None)
    with conn:
        for source in source_index.values():
            conn.execute("""insert into source_documents
             (sha,primary_source_id,source_path,page_count,document_role,aliases_json)
             values(?,?,?,?,?,?)
             on conflict(sha) do nothing""",
             (source["sha"],source["id"],source["rel"],source["count"],source["role"],
              json.dumps(source["aliases"],ensure_ascii=False)))
    already={r[0]:(r[1],r[2],r[3]) for r in
             conn.execute("select page_key,status,attempts,method from machine_page_checkpoint")}
    cache=old_cache()
    filters=set(args.only_source)
    started=time.monotonic()
    selected=0;structured=0;drafts=0;ocr_pages=0;errors=0;reviews=0
    doc_cache=set()
    ordered_sources=(sorted(source_index.values(),key=quote_priority)
                     if args.priority=="price-first" else source_index.values())
    old_checkpoint_source_sha={k.split(":",1)[0] for k in already}
    for source in ordered_sources:
        if allowed_page_keys is not None and not any(
                f"{source['sha']}:{p}" in allowed_page_keys
                for p in range(1,source["count"]+1)):continue
        if filters and not filters.intersection(source["aliases"]):continue
        if args.fresh_sources_only and source["sha"] in old_checkpoint_source_sha:
            continue
        processed_in_doc=0
        for page in range(1,source["count"]+1):
            if args.max_pages_per_document and processed_in_doc>=args.max_pages_per_document:
                break
            if args.only_page and page!=args.only_page:continue
            key=f"{source['sha']}:{page}"
            if allowed_page_keys is not None and key not in allowed_page_keys:continue
            prev=already.get(key)
            if prev and args.resume and prev[0] in TERMINAL and not args.reprocess:continue
            if prev and prev[0]=="ERROR" and not args.retry_errors:continue
            if args.max_pages and selected>=args.max_pages:break
            selected+=1
            processed_in_doc+=1
            try:
                chosen_mode=effective_mode(args.mode,prev[2] if prev else None,args.reprocess)
                chosen_rotation=(0 if args.auto_orient and not args.ocr_rotation else
                    effective_rotation(args.ocr_rotation,prev[2] if prev else None,args.reprocess))
                previous=(conn.execute(
                    "select ocr_json from machine_page_checkpoint "
                    "where page_key=? and source_sha256=? and source_id=?",
                    (f"{source['sha']}:{page-1}",source['sha'],source['id'])).fetchone()
                    if page>1 else None)
                outcome=run_page(source,page,outdir,cache,chosen_mode,args.ocr_scale,
                                 doc_cache,ocr_on_unmatched=args.ocr_on_unmatched,
                                 rotation=chosen_rotation,auto_orient=args.auto_orient,
                                 previous_page_ocr=(previous[0] if previous else None))
            except Exception as e:
                outcome=dict(status="ERROR",rows=[],error=f"{type(e).__name__}:{str(e)[:420]}",
                             review_reason="PROCESSING_FAILED_RETRYABLE",elapsed_ms=0)
            store_page(conn,source,page,outcome,1+(prev[1] if prev else 0))
            already[key]=(outcome["status"],1+(prev[1] if prev else 0),
                          outcome.get("method"))
            drafts+=len(outcome["rows"])
            structured+=outcome["status"]=="STRUCTURED"
            reviews+=outcome["status"]=="REVIEW_REQUIRED"
            errors+=outcome["status"]=="ERROR"
            ocr_pages+=str(outcome.get("method","")).startswith("OCR:")
            if selected%10==0:
                print(f"PROGRESS pages={selected} rows={drafts} OCR={ocr_pages} errors={errors}",
                      flush=True)
        if args.max_pages and selected>=args.max_pages:break
    completed=conn.execute("select count(*) from machine_page_checkpoint where status in ('STRUCTURED','REVIEW_REQUIRED','NO_TEXT')").fetchone()[0]
    total=sum(s["count"] for s in source_index.values())
    state_by_source={}
    for sha,status,count in conn.execute("select source_sha256,status,count(*) from machine_page_checkpoint group by source_sha256,status"):
        state_by_source.setdefault(sha,{})[status]=count
    document_counts={"COMPLETE":0,"IN_PROGRESS":0,"ERROR_PAGES":0,"INVALID_ZERO_PAGES":0}
    with conn:
        for doc in source_index.values():
            states=state_by_source.get(doc["sha"],{})
            finished=sum(states.get(x,0) for x in TERMINAL)
            if doc["count"]==0: state="INVALID_ZERO_PAGES"
            elif finished==doc["count"]: state="COMPLETE"
            elif states.get("ERROR",0): state="ERROR_PAGES"
            else:state="IN_PROGRESS"
            document_counts[state]+=1
            conn.execute("update source_documents set source_status=? where sha=?",(state,doc["sha"]))
    result={"unique_pdf_count":len(source_index),"total_unique_pages":total,
            "document_status":document_counts,
            "selected_pages_this_run":selected,"new_structured_pages":structured,
            "new_machine_drafts":drafts,"new_ocr_pages":ocr_pages,"new_review_pages":reviews,
            "new_errors":errors,"completed_pages_total":completed,"remaining_pages":total-completed,
            "elapsed_seconds":round(time.monotonic()-started,2),
            "db_integrity":conn.execute("pragma integrity_check").fetchone()[0],
            "foreign_key_errors":len(conn.execute("pragma foreign_key_check").fetchall()),
            "working_database":str(outdir/"machine-drafts.sqlite3"),
            "status":"IN_PROGRESS" if total>completed else
                     ("ALL_PAGES_COMPLETE_WITH_ZERO_PAGE_DOCUMENTS" if document_counts["INVALID_ZERO_PAGES"] else "MACHINE_ATTEMPTS_COMPLETE"),
            "machine_only_no_human_price_approval":True}
    conn.close()
    (outdir/"metrics.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    return result


if __name__=="__main__":
    main()

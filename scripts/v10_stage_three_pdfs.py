"""Atomically stage 436 V10 SHA-bound source-row evidence candidates into V9.
Never writes live OCR or formal price records. Data-backed permission grants
are NOT changed by this routine. Original 112 V9 items cannot be altered.
"""
from __future__ import annotations
import json,sqlite3,hashlib
from collections import Counter
from contextlib import closing
from pathlib import Path
from backend.workbench import v9_queue_store as store
from decimal import Decimal

def hashfile(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for part in iter(lambda:f.read(1024*1024),b""):
            h.update(part)
    return h.hexdigest()

MANIFEST=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019/three-pdf-original-image-ocr-recovery-manifest.json"
EXPECTED={"F0124":160,"F1005":165,"F1006":111}
def key_for(z):
    sid=z["source_id"]
    p=int(z["source_pdf_page"])
    printed=z["printed_ordinal"]
    digest=hashlib.sha256(z["original_pdf_native_line"].encode("utf8")).hexdigest()[:16]
    return f"V10:R:{sid}:{p}:{printed}:{digest}"

def run(path=store.DB):
    data=json.loads(MANIFEST.read_text("utf8"))
    records=data["candidates"]
    assert data["version"]=="V10_3_PDF_AUTOMATIC_IMAGE_OCR_CROSSCHECK_01"
    assert len(records)==436 and dict(Counter(z["source_id"] for z in records))==EXPECTED
    assert data["requires_further_review"]==8
    ids=[key_for(z) for z in records]
    if len(set(ids))!=436:raise ValueError("Repeated source row identity")
    source_shas={}
    for z in records:
        sid=z["source_id"];src=z["source_pdf_path"]
        if sid in source_shas and source_shas[sid]!=(src,z["source_sha256"]):
            raise ValueError("Mixed source PDF within ID")
        source_shas[sid]=(src,z["source_sha256"])
    for sid,(src,sha) in source_shas.items():
        if hashfile(src)!=sha:raise ValueError("Original PDF changed "+sid)
    for z in records:
        evidence=z["source_evidence"]
        if (not evidence["has_original_image_automatic_pixel_and_ocr_evidence"] or
            evidence["reviewer_original_image_checked"] or
            evidence["independent_human_readback"]):
            raise ValueError("Not a V10 machine-only source candidate")
        if hashfile(evidence["row_crop"])!=evidence["row_crop_sha256"]:
            raise ValueError("Evidence image crop SHA mismatch")
        expected={"quantity","unit","unit_price","amount","printed_ordinal"}
        if set(evidence["native_boxes"])!=expected:
            raise ValueError("Missing source word rectangles")
        q,p,a=(Decimal(str(z[k]).replace(",","")) for k in
               ("quantity","unit_price","amount"))
        if q<=0 or p<0 or a<0 or abs(q*p-a)>Decimal(".01"):
            raise ValueError("Native price amount mismatch "+key_for(z))
    with closing(store.connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            baseline=db.execute("SELECT count(*) FROM items").fetchone()[0]
            if baseline not in (112,548,783,791):
                raise ValueError(f"V9 unexpected pre-import row count {baseline}")
            counts=Counter()
            for z in records:
                key=key_for(z)
                sha=store.digest(z)
                old=db.execute("SELECT original_sha,source_sha,state,version FROM items WHERE key=?",(key,)).fetchone()
                if old is not None:
                    if old["original_sha"]!=sha or old["source_sha"]!=z["source_sha256"]:
                        raise ValueError("Conflicting old V9 evidence key "+key)
                    counts["already_staged"]+=1
                    continue
                current={k:"" for k in store.FIELDS}
                for field in ("item_name","unit","quantity","unit_price","amount"):
                    current[field]=str(z.get(field) or "")
                db.execute("""INSERT INTO items(key,category,source_id,page,source_sha,source_file,
                   original_json,original_sha,current_json,updated)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (key,"recovered",z["source_id"],int(z["source_pdf_page"]),
                    z["source_sha256"],z["source_pdf_path"],store.canonical(z),sha,
                    store.canonical(current),store.timestamp()))
                counts["newly_staged"]+=1
            after=db.execute("SELECT count(*) FROM items").fetchone()[0]
            if after not in (548,783,791):raise ValueError("V10 candidate count not as expected")
            status=db.execute("SELECT state,count(*) FROM items GROUP BY state").fetchall()
            db.commit()
            return {"total":after,**counts,"by_state":dict(status),
                    "new_sources":list(source_shas),"held_for_extra_visual_review":8}
        except Exception:
            db.rollback()
            raise

if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False,indent=2))

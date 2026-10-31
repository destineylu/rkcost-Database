"""Stage eight native printed source rows with missing independent OCR matches.
These are *low-confidence* machine proposals pending original visual review,
never marked human-checked, corrected, or approved.
"""
from __future__ import annotations
import json,hashlib
from decimal import Decimal
from collections import Counter
from contextlib import closing
from pathlib import Path
from backend.workbench import v9_queue_store as v9
from scripts.v10_stage_three_pdfs import key_for as strong_key,MANIFEST
from scripts.v10_stage_three_pdfs import hashfile
def itemkey(z):
    digest=hashlib.sha256(z["source_text_line"].encode("utf8")).hexdigest()[:16]
    return f"V10:UNVERIFIED:{z['source_id']}:{z['page']}:{z['printed_item_no']}:{digest}"
def evidence():
    src=json.loads(MANIFEST.read_text("utf8"))["unresolved"]
    if len(src)!=8 or len({itemkey(z) for z in src})!=8:raise ValueError("8 native source exceptions changed")
    return src
def run(path=v9.DB):
    rows=evidence()
    totals=Counter()
    for r in rows:
        proof=r["proof"]
        if r.get("check_issue")!="IMAGE_INK_OR_SAVED_OCR_NUMERIC_UNVERIFIED":
            raise ValueError("unexpected supplement risk")
        if not proof["original_render_numeric_boxes_ink_detected"]:
            raise ValueError("No printed ink proof")
        if proof["numeric_fields_ocr_double_checked"]:
            raise ValueError("Expected unresolved OCR")
        if hashfile(r["source_pdf"])!=r["source_sha"]:
            raise ValueError("Original SHA changed")
        if hashfile(proof["row_crop"])!=proof["row_crop_sha256"]:
            raise ValueError("Original rendered row crop changed")
        if set(proof["native_boxes"])!=set(("printed_ordinal","quantity","unit","unit_price","amount")):
            raise ValueError("Missing native word boxes")
        q,price,amt=[Decimal(r[f].replace(",","")) for f in ("printed_qty","printed_unit_rate","printed_amount")]
        if abs(q*price-amt)>Decimal(".01"):raise ValueError("Original source line arithmetic mismatch")
        totals[r["source_id"]]+=1
    if dict(totals)!={"F0124":6,"F1005":1,"F1006":1}:
        raise ValueError("Unresolved source counts changed")
    with closing(v9.connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            before=db.execute("SELECT count(*) FROM items").fetchone()[0]
            if before not in (783,791):raise ValueError("V9 staging import order wrong")
            staged=0
            for r in rows:
                original=dict(version="V10_NATIVE_IMAGE_OCR_REVIEW_01",
                    source_id=r["source_id"],source_pdf_page=int(r["page"]),
                    printed_ordinal=r["printed_item_no"],
                    item_name=r["printed_item_name"],unit=r["printed_unit"],
                    quantity=r["printed_qty"],unit_price=r["printed_unit_rate"],
                    amount=r["printed_amount"],specification="",tax_basis="",supply_mode="",price_stage="",
                    source_sha256=r["source_sha"],source_pdf_path=r["source_pdf"],
                    original_pdf_native_line=r["source_text_line"],source_evidence=r["proof"],
                    reviewer_original_image_checked=False,
                    item_name_visual_review_required=True,
                    unit_visual_review_required=True,
                    previous_ocr_price_and_amount_not_matched=True,
                    approval_status="SOURCE_NATIVE_ROW_PENDING_EXTRA_OCR_AND_IMAGE_REVIEW")
                current={x:"" for x in v9.FIELDS}
                for x in ("item_name","unit","quantity","unit_price","amount"):
                    current[x]=str(original[x])
                key=itemkey(r)
                sha=v9.digest(original)
                old=db.execute("SELECT original_sha,source_sha FROM items WHERE key=?",(key,)).fetchone()
                if old:
                    if old["original_sha"]!=sha or old["source_sha"]!=r["source_sha"]:
                        raise ValueError("Immutable V9 source mismatch "+key)
                    continue
                db.execute("""INSERT INTO items(key,category,source_id,page,source_sha,source_file,
                  original_json,original_sha,current_json,updated) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                  (key,"recovered",r["source_id"],int(r["page"]),r["source_sha"],
                   r["source_pdf"],v9.canonical(original),sha,v9.canonical(current),v9.timestamp()))
                staged+=1
            final=dict(db.execute("select category,count(*) from items group by category").fetchall())
            if final!={"recovered":539,"amount_anomaly":252}:
                raise ValueError("V9 lower-confidence source row incomplete")
            db.commit()
            return {"staged":staged,"total":791,"native_ocr_mismatch_flagged":8,
                    "need_original_image_review":8,"no_business_approval":True}
        except Exception:
            db.rollback()
            raise
if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False,indent=2))

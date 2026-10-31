"""Apply three source-image-assisted, machine-only OCR corrections.

Source-specific QA, NOT a general parsing rule and NOT price approval.
--apply is explicit. Original OCR JSON remains unchanged. Corrections are
validated against existing OCR draft values and SHA256 of source PDF/crops.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01"
QA=BASE/"qa-reports/three-exceptions-20261015"
DB=BASE/"machine-drafts.sqlite3"

FIXES=[
 {"source_id":"F3427","page":1,"row_index":15,
  "before":{"amount":"182750"},
  "after":{"amount":"￥1,327.50"},
  "crop":"F3427-amount-seal-filtered.png",
  "basis":"High-resolution source PDF image with red-seal suppression: printed ￥1,327.50; 150 x ￥8.85 confirms it."},
 {"source_id":"F3438","page":1,"row_index":1,
  "before":{"unit_price":"420.100","amount":"12600.00增值税率"},
  "after":{"unit_price":"420.00","amount":"12,600.00"},
  "crop":"F3438-price-seal-filtered.png",
  "more_crops":["F3438-amount-seal-filtered.png"],
  "basis":"Source PDF printed unit rate 420.00 and tax-included amount 12,600.00 after separating overlapping red stamp and adjacent VAT remark; 30 x 420.00 = 12,600.00."},
 {"source_id":"F3039","page":1,"row_index":1,
  "before":{"item_name":"机(PDC版, VO版)","amount":None},
  "after":{"item_name":"工业数字相机（PDC版，VO版）","amount":"54036.8"},
  "crop":"F3039-item_name-roi.png",
  "more_crops":["F3039-amount-roi.png"],
  "basis":"Source PDF printed 工业数字相机（PDC版，VO版） and 54036.8 on first row; isolated high-resolution PP-OCRv5 reconfirmed both; 8 x 6754.6 = 54036.8."},
]
ALLOWED_FIELDS={"item_name","unit","quantity","unit_price","amount"}

def digest(p:Path):
    sha=hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            sha.update(chunk)
    return sha.hexdigest()

def numeric(v):
    return Decimal(v.replace("￥","").replace("¥","").replace(",",""))

def run(*,apply:bool=False,db=DB):
    db=Path(db)
    if not db.is_file():raise RuntimeError("Machine database missing")
    conn=sqlite3.connect(f"file:{db.as_posix()}?mode={'rw' if apply else 'ro'}",uri=True)
    conn.row_factory=sqlite3.Row
    report=[]
    try:
        for fix in FIXES:
            sid=fix["source_id"]
            q=conn.execute("""select r.*,p.ocr_json,p.source_sha256 page_sha,p.page_key source_page_key,
                               d.source_path from machine_row_drafts r
                   join machine_page_checkpoint p on r.page_key=p.page_key
                   join source_documents d on d.sha=p.source_sha256
                   where r.source_id=? and r.page_number=? and r.row_index=? and r.group_index=0
                   and r.draft_status='MACHINE_DRAFT'""",
                (sid,fix["page"],fix["row_index"])).fetchall()
            if len(q)!=1:raise RuntimeError(f"{sid}: expected exactly one machine-only draft, got {len(q)}")
            row=q[0]
            orig=(ROOT/row["source_path"]).resolve()
            if ROOT.resolve() not in orig.parents:raise RuntimeError("Source path escapes project")
            if digest(orig)!=row["source_sha256"]:raise RuntimeError(f"{sid}: source PDF SHA changed")
            ocr=Path(row["ocr_json"])
            if not ocr.is_file():raise RuntimeError(f"{sid}: missing original OCR JSON")
            crop_paths=[QA/fix["crop"]]+[QA/name for name in fix.get("more_crops",[])]
            if not all(p.is_file() for p in crop_paths):raise RuntimeError(f"{sid}: missing evidence crops")
            evid=json.loads(row["evidence_json"])
            prev=evid.get("qa_visual_source_correction")
            already=prev is not None and all(row[k]==v for k,v in fix["after"].items())
            if already:
                if prev.get("source_pdf_sha256")!=row["source_sha256"]:
                    raise RuntimeError(f"{sid}: QA correction attached to another source")
                if prev.get("original_ocr_json_sha256")!=digest(ocr):
                    raise RuntimeError(f"{sid}: original OCR evidence has changed")
                state="ALREADY_APPLIED"
            else:
                if prev is not None:raise RuntimeError(f"{sid}: other correction exists")
                if not set(fix["after"]).issubset(ALLOWED_FIELDS):
                    raise RuntimeError("Correction to prohibited field")
                for key,old in fix["before"].items():
                    if row[key]!=old:raise RuntimeError(f"{sid}: before-value drift at {key}: {row[key]!r} vs {old!r}")
                if fix["source_id"]=="F3427" or fix["source_id"]=="F3438" or fix["source_id"]=="F3039":
                    qty=fix["after"].get("quantity",row["quantity"])
                    price=fix["after"].get("unit_price",row["unit_price"])
                    amount=fix["after"].get("amount",row["amount"])
                    if numeric(qty)*numeric(price)!=numeric(amount):
                        raise RuntimeError(f"{sid}: corrected values do not reconcile")
                state="READY_TO_APPLY"
            entry={"source_id":sid,"page":fix["page"],"row_index":fix["row_index"],
                   "draft_id":row["draft_id"],"source_pdf_sha256":row["source_sha256"],
                   "original_ocr_json":str(ocr),"original_ocr_json_sha256":digest(ocr),
                   "original_fields":fix["before"],"proposed_fields":fix["after"],
                   "evidence_crops":[{"path":str(p),"sha256":digest(p)} for p in crop_paths],
                   "basis":fix["basis"],"state":state,
                   "business_review_status":"REVIEW_REQUIRED",
                   "approval_status":"NOT_HUMAN_APPROVED"}
            report.append(entry)
        if apply:
            with conn:
                for fix,entry in zip(FIXES,report):
                    if entry["state"]=="ALREADY_APPLIED":continue
                    did=entry["draft_id"]
                    row=conn.execute("select * from machine_row_drafts where draft_id=?",(did,)).fetchone()
                    evidence=json.loads(row["evidence_json"])
                    evidence["qa_visual_source_correction"]={
                       **entry,
                       "reviewed_by":"AI_ASSISTED_IMAGE_INSPECTION_NOT_ENGINEER",
                       "recorded_at_utc":datetime.now(timezone.utc).isoformat(),
                       "machine_only":True}
                    values={**{k:row[k] for k in ALLOWED_FIELDS},**fix["after"]}
                    conn.execute("""update machine_row_drafts set
                       item_name=?,unit=?,quantity=?,unit_price=?,amount=?,
                       arithmetic_status='PASS',review_status='REVIEW_REQUIRED',
                       evidence_json=? where draft_id=? and draft_status='MACHINE_DRAFT'""",
                       (values["item_name"],values["unit"],values["quantity"],
                        values["unit_price"],values["amount"],json.dumps(evidence,ensure_ascii=False),did))
            for entry in report:
                entry["state"]="APPLIED" if entry["state"]=="READY_TO_APPLY" else "ALREADY_APPLIED"
        report_obj={"scope":"three-exceptions-source-visual-qa","mode":"apply" if apply else "dry-run",
                   "machine_only":True,"not_human_approved":True,"records":report}
        QA.mkdir(parents=True,exist_ok=True)
        destination=QA/("source-visual-corrections-applied.json" if apply else "source-visual-corrections-proposed.json")
        destination.write_text(json.dumps(report_obj,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps({"mode":report_obj["mode"],"corrections":
            [(x["source_id"],x["state"],x["proposed_fields"]) for x in report],
            "machine_only":True,"report":str(destination),
            "integrity":conn.execute("pragma integrity_check").fetchone()[0],
            "foreign_key_errors":len(conn.execute("pragma foreign_key_check").fetchall())},
            ensure_ascii=False,indent=2))
        return report
    finally:
        conn.close()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--apply",action="store_true",
        help="Explicitly update only these 3 machine drafts, never formal prices")
    args=parser.parse_args()
    run(apply=args.apply)

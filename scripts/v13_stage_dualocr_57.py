"""V13 strict 57 dual-engine item-code + source-unit machine-only additions.

No arithmetic truth or contract scope approval is asserted. Only original
source PDFs and frozen OCR JPEG / independently recognized unit crops backed
by SHA256 plus a 12-digit code recognized independently by v5 and v6.

Build auditable manifest, then idempotently stage PENDING in V9 sidecar.
"""
from __future__ import annotations
import csv,json,re,sqlite3,hashlib
from pathlib import Path
from collections import Counter
from contextlib import closing
from decimal import Decimal
from datetime import datetime,timezone
from backend.workbench import v9_queue_store as v9

ROOT=v9.ROOT
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
RECON=QA/"V12-294-HOLD-NAME-UNIT-CODE-OR-PROVENANCE.csv"
JOURNAL=QA/"v13-independent-v6-294/v13-294-ppocrv6-independent-journal.jsonl"
MANIFEST=QA/"v13-independent-v6-294/v13-57-dual-OCR-source-unit-stage-manifest.json"
CLASSES=("INDEPENDENT_12_DIGITS_AGREE","V6_UNIT_CANDIDATE_OLD_OCR_DISAGREES")
NORMAL={"m²":"m2","m³":"m3","㎡":"m2","平方米":"m2","立方米":"m3","米":"m"}
VALID={"m","m2","m3","kg","台","项","个","套","块","盏","根","樘","节","组","处","张","片","L","次"}
def hashfile(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):h.update(chunk)
    return h.hexdigest()
def codekey(r):return "V13:R:"+r["source_id"]+":"+str(int(r["source_pdf_page"]))+":"+r["row_evidence_key"]
def load():
    with RECON.open(encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
    if len(rows)!=294:raise ValueError("294 held cohort changed")
    prior={r["row_evidence_key"]:r for r in rows}
    second=[json.loads(x) for x in JOURNAL.read_text("utf8").splitlines()]
    if len(second)!=294 or len({x["row_evidence_key"] for x in second})!=294:
        raise ValueError("V6 second recognition must complete all 294")
    if set(prior)!={x["row_evidence_key"] for x in second}:
        raise ValueError("V6 recognized wrong crop cohort")
    return prior,second
def norm_unit(s):
    s=str(s).strip().replace("²","2").replace("³","3")
    return NORMAL.get(s,s)
def eligible(r,z):
    return (
      z["item_code_agreement"]==CLASSES[0] and z["unit_agreement"]==CLASSES[1]
      and z["v6_item_code_numeric"]==r["printed_item_code"]
      and len(r["printed_item_code"])==12
      and z["v6_item_code_score"]>=.90 and z["v6_unit_score"]>=.95
      and norm_unit(z["v6_unit_text"]) in VALID
      and float(r["source_name_ocr_confidence"] or 0)>=.83
      and float(r["minimum_ocr_numeric_recognition_confidence"])>=.90
      and len(r["source_bound_item_name"])>=2
      and r["all_three_numeric_image_cells_have_ink"]=="TRUE"
      and r["provenance_pdf_sha256_checked"]=="TRUE"
      and r["machine_ocr_image_sha256_verified"]=="TRUE"
      and z["source_pdf_sha256"]==r["source_sha256"]
      and z["source_image_sha256"]==r["machine_image_expected_sha256"]
    )
def original(r,z):
    unit=norm_unit(z["v6_unit_text"])
    q,p,a=[Decimal(r[k].replace(",","")) for k in ("quantity","comprehensive_rate","amount")]
    if q<=0 or p<0 or a<0 or abs(q*p-a)>Decimal(".015"):
        raise ValueError("Wrong source arithmetic")
    return dict(version="V13_BOQ_OCRV5_OCRV6_ITEMCODE_UNIT_CORROBORATED_01",
        source_id=r["source_id"],source_pdf_page=int(r["source_pdf_page"]),
        source_pdf_path=r["source_pdf"],source_sha256=r["source_sha256"],
        item_name=r["source_bound_item_name"],unit=unit,
        quantity=r["quantity"],unit_price=r["comprehensive_rate"],amount=r["amount"],
        printed_ordinal=r["printed_item_code"],
        specification="",tax_basis="",supply_mode="",price_stage="",
        source_evidence=dict(
            previous_OCR_V5_name=r["source_bound_item_name"],
            previous_OCR_V5_name_location=r["source_name_cells_json"],
            OCRV5_Q_rate_amount_boxes=r["printed_cells_ocr_box_json"],
            v5_OCR_code=r["printed_item_code"],v6_OCR_code=z["v6_item_code_numeric"],
            v6_item_code_score=z["v6_item_code_score"],v6_code_crop=z["code_crop"],
            v6_code_crop_SHA256=z["code_crop_SHA"],
            v5_OCR_unit=r["unit_ocr"],v6_OCR_unit=z["v6_unit_text"],
            v6_unit_score=z["v6_unit_score"],v6_unit_crop=z["unit_crop"],
            v6_unit_crop_SHA256=z["unit_crop_SHA"],
            unit_image_bbox=z["unit_source_bbox"],
            source_OCR_page_image=r["machine_ocr_image_path"],
            source_OCR_page_image_SHA256=r["machine_image_expected_sha256"],
            v5_numeric_confidence=r["minimum_ocr_numeric_recognition_confidence"],
            row_baseline=r["printed_row_baseline_y"],
            original_PDF_line_human_verified=False,
            independent_rate_amount_second_OCR_verified=False,
            original_PDF_all_printed_priced_rows_reconciled=False),
        source_price_machine_only=True,original_PDF_all_rows_complete=False,
        contract_cost_scope_tax_price_stage_unverified=True,
        proposal_requires_RK_source_and_business_review=True,
        formally_HUMAN_CONFIRMED=False)
def build():
    raw,v6=load()
    selected=[]
    for z in v6:
        r=raw[z["row_evidence_key"]]
        if eligible(r,z):
            selected.append(dict(key=codekey(r),original=original(r,z)))
    if len(selected)!=57:raise ValueError(f"Expected 57 independently corroborated source-code/unit rows, got {len(selected)}")
    if len({x["key"] for x in selected})!=57:raise ValueError("Duplicate 57 source row identity")
    # Original and crop integrity before immutable sidecar import.
    hashes={}
    for it in selected:
        o=it["original"];sid=o["source_id"];proof=o["source_evidence"]
        hashes[o["source_pdf_path"]]=o["source_sha256"]
        hashes[proof["source_OCR_page_image"]]=proof["source_OCR_page_image_SHA256"]
        hashes[proof["v6_code_crop"]]=proof["v6_code_crop_SHA256"]
        hashes[proof["v6_unit_crop"]]=proof["v6_unit_crop_SHA256"]
    for p,h in hashes.items():
        if hashfile(p)!=h:raise ValueError("A V13 source or OCR unit crop has changed "+p)
    payload=dict(version="V13_57_MACHINE_PROVISIONAL_INDEPENDENT_UNIT_AND_CODE",
        prepared_at_utc=datetime.now(timezone.utc).isoformat(),
        held_source_294_file_sha=hashfile(RECON),
        v6_journal_file_sha=hashfile(JOURNAL),
        original_unstaged_held_rows=294,
        machine_only_eligible_count=57,
        held_unchanged_unstaged_count=237,
        no_formal_approval=True,
        items=sorted(selected,key=lambda x:x["key"]))
    MANIFEST.write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding="utf8")
    return dict(ready=57,remaining=237,sha=hashfile(MANIFEST))
def manifest_items():
    payload=json.loads(MANIFEST.read_text("utf8"))
    if (payload["version"],payload["machine_only_eligible_count"])!=(
       "V13_57_MACHINE_PROVISIONAL_INDEPENDENT_UNIT_AND_CODE",57):
        raise ValueError("Wrong V13 manifest identity")
    if payload["held_source_294_file_sha"]!=hashfile(RECON) or payload["v6_journal_file_sha"]!=hashfile(JOURNAL):
        raise ValueError("V13 frozen input evidence changed")
    rows=payload["items"]
    if len(rows)!=57 or len({x["key"] for x in rows})!=57:raise ValueError("57 source rows not unique")
    return rows
def stage(path=v9.DB):
    items=manifest_items()
    with closing(v9.connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            size=db.execute("SELECT count(*) FROM items").fetchone()[0]
            if size not in (1397,1454):raise ValueError("V13 only follows the prior 1397 cohort")
            count=0
            for item in items:
                o=item["original"];sha=v9.digest(o);key=item["key"]
                previous=db.execute("SELECT original_sha,source_sha FROM items WHERE key=?",(key,)).fetchone()
                if previous:
                    if previous["original_sha"]!=sha or previous["source_sha"]!=o["source_sha256"]:
                        raise ValueError("V13 immutable source proof changed")
                    continue
                fields={k:"" for k in v9.FIELDS}
                for f in ("item_name","unit","quantity","unit_price","amount"):
                    fields[f]=str(o[f])
                db.execute("""INSERT INTO items (key,category,source_id,page,source_sha,source_file,
                 original_json,original_sha,current_json,updated) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (key,"recovered",o["source_id"],o["source_pdf_page"],o["source_sha256"],o["source_pdf_path"],
                     v9.canonical(o),sha,v9.canonical(fields),v9.timestamp()))
                count+=1
            result=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
            if result!={"recovered":1202,"amount_anomaly":252}:
                raise ValueError("V13 final sidecar queue count mismatch")
            db.commit()
            return dict(inserted=count,total=1454,by_category=result,
                        independent_code_unit_OCR_cohort=57,still_unstaged=237,
                        formal_price_publications=0)
        except Exception:
            db.rollback()
            raise
if __name__=="__main__":
    import sys
    print(json.dumps(build() if "--prepare" in sys.argv[1:] else stage(),ensure_ascii=False,indent=2))

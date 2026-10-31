"""V12: auditable 606-name/unit-complete BOQ draft staging manifest + importer.

Original PDF/machine checkpoint/price Registry are read-only.
Only machine-only proposals are staged into isolated V9, all PENDING.
A source numeric result is NOT a human source-image signoff.
"""
from __future__ import annotations
from collections import Counter
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import csv,json,hashlib,sqlite3
from backend.workbench import v9_queue_store as v9

ROOT=v9.ROOT
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
RECON=QA/"V12-900-NAME-UNIT-RECONCILIATION.csv"
MANIFEST=QA/"V12-BOQ-606-MACHINE-PROPOSAL-IMPORT-MANIFEST.json"
DB=BASE/"machine-drafts.sqlite3"
EXPECTED_COUNT=606
def file_hash(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):h.update(chunk)
    return h.hexdigest()
def candidates():
    with RECON.open("r",encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    if len(rows)!=900:raise ValueError("V12 strict 900 source row cohort changed")
    selected=[x for x in rows if x["staging_ready_MACHINE_ONLY"]=="TRUE"
              and len(x["printed_item_code"])==12
              and x["source_bound_unit"] and x["source_bound_item_name"]]
    if len(selected)!=EXPECTED_COUNT:raise ValueError(f"V12 freeze expected {EXPECTED_COUNT}, got {len(selected)}")
    if len({x["row_evidence_key"] for x in selected})!=len(selected):
        raise ValueError("Duplicate OCR source row")
    return rows,selected

def key_for(r):
    return f"V12:R:{r['source_id']}:{int(r['source_pdf_page'])}:{r['row_evidence_key']}"

def make_item(r):
    q,rate,amount=[Decimal(r[k].replace(",","")) for k in
                   ("quantity","comprehensive_rate","amount")]
    if q<=0 or rate<0 or amount<0 or abs(q*rate-amount)>Decimal(".015"):
        raise ValueError("Independent BOQ quantity/rate/amount mismatch")
    if not 2<=len(r["source_bound_item_name"])<=90:
        raise ValueError("Source item name not safe")
    if r["recognized_unit_trusted"]!="TRUE" or r["full_length_item_code"]!="TRUE":
        raise ValueError("Unit/code not approved by source OCR gate")
    if r["provenance_pdf_sha256_checked"]!="TRUE" or r["machine_ocr_image_sha256_verified"]!="TRUE":
        raise ValueError("Proof hash absent")
    if r["numeric_ocr_source_and_rendering_strong"]!="TRUE":
        raise ValueError("OCR numeric+image consistency not met")
    evidence={
        "source_ocr_image":r["machine_ocr_image_path"],
        "source_ocr_image_sha":r["machine_image_expected_sha256"],
        "printed_cells_ocr_box_json":r["printed_cells_ocr_box_json"],
        "source_name_cells_json":r["source_name_cells_json"],
        "source_name_capture_method":r["source_name_capture_method"],
        "source_name_ocr_confidence":r["source_name_ocr_confidence"],
        "unit_capture_method":r["source_unit_capture_method"],
        "numeric_cell_pixel_proof_json":r["numeric_cell_pixel_proof_json"],
        "OCR_digit_confidences":{
            k:r[k] for k in ("quantity_ocr_confidence","rate_ocr_confidence","amount_ocr_confidence")},
        "OCR_quantity_rate_amount_arithmetic_delta":r["arithmetic_difference"],
        "row_baseline_in_OCR_image_pixels":r["printed_row_baseline_y"],
        "original_source_image_human_inspected":False,
        "source_pdf_native_text_verification":False,
    }
    obj=dict(version="V12_BOQ_STRICT_OCR_SOURCE_ROW_PROPOSAL_01",
        source_id=r["source_id"],source_pdf_page=int(r["source_pdf_page"]),
        printed_ordinal=r["printed_item_code"],
        item_name=r["source_bound_item_name"],
        unit=r["source_bound_unit"],quantity=r["quantity"],
        unit_price=r["comprehensive_rate"],amount=r["amount"],
        specification="",tax_basis="",supply_mode="",price_stage="",
        source_sha256=r["source_sha256"],source_pdf_path=r["source_pdf"],
        row_evidence_key=r["row_evidence_key"],
        source_evidence=evidence,verified_status="MACHINE_ONLY_OCR_ROW_POSITION_AMOUNT_INTERNAL_AGREEMENT",
        original_source_name_unit_human_verified=False,
        separate_independent_text_engine_amount_readback=False,
        original_PDF_all_rows_complete=False,
        stage_for_RK_source_review_only=True,
        source_price_printed_approval=False)
    return obj
def build_manifest():
    allrows,rs=candidates()
    known=set()
    hashes={}
    for r in rs:
        sid=r["source_id"];sha=r["source_sha256"];pdf=r["source_pdf"]
        if sid in hashes and hashes[sid]!=(pdf,sha):
            raise ValueError("One source ID maps to changing PDF")
        hashes[sid]=(pdf,sha)
    for sid,(path,sha) in hashes.items():
        if file_hash(path)!=sha:raise ValueError("Original PDF changed "+sid)
    image_files={}
    items=[]
    for r in rs:
        p=r["machine_ocr_image_path"];expect=r["machine_image_expected_sha256"]
        if p in image_files and image_files[p]!=expect:raise ValueError("OCR image SHA conflict")
        image_files[p]=expect
        original=make_item(r);key=key_for(r)
        if key in known:raise ValueError("Repeat row identity")
        known.add(key)
        items.append(dict(key=key,original=original))
    for path,sha in image_files.items():
        if file_hash(path)!=sha:raise ValueError("Original OCR-rendered page image modified")
    keys=sorted(known)
    data=dict(version="V12_BOQ_MACHINE_STAGING_MANIFEST_01",
      written_utc=datetime.now(timezone.utc).isoformat(),
      csv_sha256=file_hash(RECON),
      input_candidate_rows=900,
      import_strict_source_proposals=len(items),
      distinct_verified_source_pdfs=len(hashes),
      page_images_sha_verified=len(image_files),
      held_low_certainty_OCR_items=900-len(items),
      excluded_from_source_pattern_price_recall_claims=True,
      actual_source_PDF_invoice_contract_stage_not_independently_verified=True,
      V9_requires_RK_image_and_business_context_review=True,
      human_confirmed=0,
      keys=keys,items=sorted(items,key=lambda x:x["key"]))
    if (len(keys),len(image_files),len(hashes))!=(606,166,30):
        raise ValueError("Unexpected V12 source/page cardinality")
    tmp=MANIFEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    tmp.replace(MANIFEST)
    return dict(records=len(items),sources=len(hashes),pages=len(image_files),
                manifest=str(MANIFEST),manifest_sha=file_hash(MANIFEST))
def manifest_items():
    data=json.loads(MANIFEST.read_text("utf8"))
    if data["version"]!="V12_BOQ_MACHINE_STAGING_MANIFEST_01" or (
        data["import_strict_source_proposals"],data["input_candidate_rows"],
        data["held_low_certainty_OCR_items"])!=(606,900,294):
        raise ValueError("V12 frozen manifest count changed")
    if data["csv_sha256"]!=file_hash(RECON):
        raise ValueError("Source recovery CSV changed after manifest freeze")
    keys=[x["key"] for x in data["items"]]
    if len(keys)!=606 or sorted(keys)!=data["keys"] or len(set(keys))!=606:
        raise ValueError("V12 source key mismatch")
    for record in data["items"]:
        if key_for({"source_id":record["original"]["source_id"],
                    "source_pdf_page":record["original"]["source_pdf_page"],
                    "row_evidence_key":record["original"]["row_evidence_key"]})!=record["key"]:
            raise ValueError("V12 item identity changed")
    return data["items"]
def stage(path=v9.DB):
    items=manifest_items()
    sources={r["original"]["source_id"]:(r["original"]["source_pdf_path"],
              r["original"]["source_sha256"]) for r in items}
    for sid,(file,expected) in sources.items():
        if file_hash(file)!=expected:raise ValueError("V12 original PDF SHA mismatch "+sid)
    with closing(v9.connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            old=db.execute("select count(*) from items").fetchone()[0]
            if old not in (791,1397,1454):raise ValueError("V12 must follow frozen 791 V9 items")
            added=0
            for entry in items:
                original=entry["original"];key=entry["key"]
                fields={k:"" for k in v9.FIELDS}
                for name in ("item_name","unit","quantity","unit_price","amount"):
                    fields[name]=str(original[name])
                chk=v9.digest(original)
                old_item=db.execute("SELECT original_sha,source_sha FROM items WHERE key=?",(key,)).fetchone()
                if old_item:
                    if old_item["original_sha"]!=chk or old_item["source_sha"]!=original["source_sha256"]:
                        raise ValueError("V12 source rows cannot be overwritten: "+key)
                    continue
                db.execute("""INSERT INTO items(key,category,source_id,page,source_sha,source_file,
                       original_json,original_sha,current_json,updated)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (key,"recovered",original["source_id"],int(original["source_pdf_page"]),
                    original["source_sha256"],original["source_pdf_path"],
                    v9.canonical(original),chk,v9.canonical(fields),v9.timestamp()))
                added+=1
            totals=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
            if totals not in ({"recovered":1145,"amount_anomaly":252},
                              {"recovered":1202,"amount_anomaly":252}):
                raise ValueError("V12 result not exact "+str(totals))
            db.commit()
            return dict(inserted=added,total=sum(totals.values()),by_category=totals,
                        still_machine_only=True,new_source_documents=len(sources))
        except Exception:
            db.rollback();raise
if __name__=="__main__":
    import sys
    print(json.dumps(build_manifest() if sys.argv[1:] == ["--prepare"] else stage(),
                     ensure_ascii=False,indent=2))

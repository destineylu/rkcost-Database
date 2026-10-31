"""Stage 235 new machine arithmetic-exception rows in V9, excluding 17 old.
No amount changes, no pricing publication, preserves V9 immutable evidence.
Run AFTER v10 436 recovery import; requires 548 existing staging items.
"""
from __future__ import annotations
from collections import Counter
from contextlib import closing
from pathlib import Path
from decimal import Decimal
import json,csv
from backend.workbench import v9_queue_store as store

QA=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
SRC=QA/"ALL-252-amount-difference-source-evidence.csv"
def get_rows():
    with SRC.open("r",encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    if len(rows)!=252:raise ValueError("252 QC source rows not complete")
    new=[x for x in rows if x["appears_in_existing_v9_anomaly"]=="FALSE"]
    if len(new)!=235:raise ValueError("Expected 235 distinct new amount review rows")
    if len({x["draft_id"] for x in new})!=235:raise ValueError("Same draft listed twice")
    return new
def key_for(x):return "V10:A:"+x["draft_id"]
def run(path=store.DB):
    rows=get_rows()
    with closing(store.connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            old=db.execute("select count(*) from items").fetchone()[0]
            if old not in (548,783,791):raise ValueError("Unsafe staging cohort size "+str(old))
            created=0
            for x in rows:
                o=dict(version="V10_MACHINE_ARITHMETIC_EXCEPTION_01",
                   source_id=x["source_id"],page=int(x["source_pdf_page"]),
                   source_pdf=x["source_file"],source_pdf_sha256=x["source_sha256"],
                   draft_id=x["draft_id"],
                   item_name=x["current_item_name"],quantity=x["quantity"],
                   unit=x["unit"],unit_price=x["machine_unit_rate"],
                   machine_amount=x["machine_amount"],
                   proposed_amount=None,
                   arithmetic_expected_not_original_evidence=x["machine_multiplication_result"],
                   difference=x["delta_machine_amount_minus_product"],
                   rounding_tolerance=x["rounding_maximum_from_two_decimal_unit_price"],
                   visual_issue_category=x["review_priority"],
                   original_pdf_page_machine_amount_match=x["original_native_pdf_page_has_machine_amount"],
                   previous_ocr_page_machine_amount_match=x["previous_ocr_page_has_machine_amount"],
                   source_page_native_amount_match_not_row_proof=True,
                   original_page_image_not_human_verified=True,
                   source_evidence={"row_bbox_from_parser":x["row_bbox_from_parser"],
                    "method":x["original_field_binding_method"]},
                   corrected_amount_unresolved=True,
                   human_signoff=False)
                original_sha=store.digest(o)
                key=key_for(x)
                past=db.execute("SELECT source_sha,original_sha FROM items WHERE key=?",(key,)).fetchone()
                if past is not None:
                    if past["source_sha"]!=x["source_sha256"] or past["original_sha"]!=original_sha:
                        raise ValueError("Immutable V9 mismatch "+key)
                    continue
                current={k:"" for k in store.FIELDS}
                for field,target in (("item_name","current_item_name"),("unit","unit"),
                       ("quantity","quantity"),("unit_price","machine_unit_rate"),
                       ("amount","machine_amount")):
                    current[field]=str(x[target] or "")
                db.execute("""INSERT INTO items(key,category,source_id,page,source_sha,source_file,
                    original_json,original_sha,current_json,updated) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (key,"amount_anomaly",x["source_id"],int(x["source_pdf_page"]),
                     x["source_sha256"],x["source_file"],store.canonical(o),original_sha,
                     store.canonical(current),store.timestamp()))
                created+=1
            counts=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
            if counts not in ({"recovered":531,"amount_anomaly":252},
                              {"recovered":539,"amount_anomaly":252}):
                raise ValueError("Incomplete amount anomaly import: "+str(counts))
            db.commit()
            return dict(inserted=created,all_candidates=sum(counts.values()),
                        reviewed_actual_human=0,groups=counts)
        except Exception:
            db.rollback();raise
if __name__=="__main__":
    print(json.dumps(run(),ensure_ascii=False,indent=2))

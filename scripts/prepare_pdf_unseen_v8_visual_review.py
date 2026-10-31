"""Prepare source-image review sheets AFTER a fully frozen 100-PDF blind run.

This tool cannot grade OCR accuracy. The source printed item lines and fields
MUST be checked independently before filling review labels. At fewer than 100
attempted pages the tool refuses to create any QA evaluation outputs.
"""
from __future__ import annotations
import csv,hashlib,json,random,sqlite3
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import DATA,ROOT,verified_page_selection,sources,sha256

COHORT=DATA/"blind100-unseen-after-v8-20261016"
MANIFEST=COHORT/"selection.json"
RULES=COHORT/"evaluation-rules.json"
DB=COHORT/"run/machine-drafts.sqlite3"
OUT=COHORT/"human-source-visual-review"
PAGES=OUT/"all-100-pages-visual-ledger.csv"
FIELDS=OUT/"deterministic-50-rows-field-audit.csv"
METADATA=OUT/"review-prep-metadata.json"

def write_csv(path,records):
    assert records
    with path.open("x",encoding="utf-8-sig",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(records[0]))
        writer.writeheader();writer.writerows(records)

def run():
    if any(p.exists() for p in (PAGES,FIELDS,METADATA)):
        raise RuntimeError("Review outputs already exist, do not overwrite")
    selected=verified_page_selection(MANIFEST,sources())
    assert len(selected)==100
    rules=json.loads(RULES.read_text("utf8"))
    manifest=json.loads(MANIFEST.read_text("utf8"))
    seed=rules["row_sample_seed"];sample_size=rules["row_sample_n"]
    con=sqlite3.connect(DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    con.row_factory=sqlite3.Row
    cp={row["page_key"]:dict(row) for row in con.execute("select * from machine_page_checkpoint")}
    if len(cp)!=100 or any(x not in selected for x in cp):
        print(json.dumps(dict(status="NOT_READY",completed_pages=len(cp),expected=100,
            blocked="Must finish all 100 source PDF pages before issuing visual review sheets."),
            ensure_ascii=False,indent=2))
        con.close();return
    if any(p["status"]=="ERROR" for p in cp.values()):
        con.close();raise RuntimeError("ERROR pages unresolved, no scored output")
    if con.execute("pragma integrity_check").fetchone()[0]!="ok":
        raise RuntimeError("WORK_DB_CORRUPTION")
    if con.execute("pragma foreign_key_check").fetchall():
        raise RuntimeError("WORK_DB_FOREIGN_KEY_ERRORS")
    docs={r["sha"]:dict(r) for r in con.execute("select sha,source_path from source_documents")}
    page_rows=[]
    for item in manifest["rows"]:
        key=item["source_sha256"]+":"+str(item["page_number"])
        x=cp[key];src=docs[item["source_sha256"]]
        page_rows.append(dict(
            source_id=item["source_id"],source_sha256=item["source_sha256"],
            source_pdf_path=str(ROOT/src["source_path"]),
            pdf_page_1based=item["page_number"],machine_status=x["status"],
            machine_ocr_method=x["method"],machine_ocr_source_image=x["image_path"],
            machine_drafts=x["draft_count"],
            reviewer_source_page_class="UNREVIEWED",
            reviewer_all_source_item_lines="",
            reviewer_missing_item_lines="",
            reviewer_wrong_price_bindings="",
            reviewer_notes="",
            reviewer_is_human_engineer="FALSE",
            review_complete="FALSE"))
    candidates=[]
    for z in con.execute("select * from machine_row_drafts"):
        r=dict(z)
        sha=r["source_sha256"]
        assert r["page_key"] in selected
        key=sha+":"+str(r["page_number"])+":"+str(r["row_index"])
        rank=hashlib.sha256((str(seed)+"|"+key).encode("utf8")).hexdigest()
        evid=json.loads(r["evidence_json"] or "{}")
        flags=[]
        for k in ("unit","quantity","unit_price","amount","item_name"):
            if r[k] is None:flags.append("MISSING_"+k.upper())
        if r["arithmetic_status"]!="PASS":flags.append("NON_PASS_TWO_FACTOR")
        if any(x in (evid.get("record_type") or "") for x in
               ("ANNUAL","COMPONENT","MULTIFACTOR")):flags.append("NONSTANDARD_SOURCE_PRICE_BASIS")
        candidates.append((rank,r,flags,evid))
    candidates.sort(key=lambda t:t[0])
    selected_rows=[];per_doc={}
    for rank,row,flags,evid in candidates:
        sha=row["source_sha256"]
        if per_doc.get(sha,0)>=2:continue
        selected_rows.append((rank,row,flags))
        per_doc[sha]=per_doc.get(sha,0)+1
        if len(selected_rows)>=sample_size:break
    audit=[]
    for rank,r,flags in selected_rows:
        item=cp[r["page_key"]]
        source=docs[r["source_sha256"]]
        record=dict(
            source_id=r["source_id"],source_sha256=r["source_sha256"],
            original_pdf_path=str(ROOT/source["source_path"]),pdf_page_1based=r["page_number"],
            row_index=r["row_index"],draft_id=r["draft_id"],
            source_machine_image=item["image_path"],
            machine_item_name=r["item_name"],machine_unit=r["unit"],
            machine_quantity=r["quantity"],machine_unit_price=r["unit_price"],
            machine_amount=r["amount"],
            arithmetic_status=r["arithmetic_status"],
            risk_flags=";".join(flags),deterministic_sample_sha256=rank,
            source_item_name_verified="UNREVIEWED",
            source_unit_verified="UNREVIEWED",
            source_quantity_verified="UNREVIEWED",
            source_unit_price_verified="UNREVIEWED",
            source_amount_verified="UNREVIEWED",
            source_ocr_not_separately_printed_fields="",
            reviewed_original_pdf_image="FALSE",
            human_signoff="FALSE",
            reviewer_notes="")
        audit.append(record)
    if not audit:
        # Allow a fully completed all-zero 100-page run with an explicit
        # no-rows decision, instead of fabricating an item sample.
        audit=[dict(source_id="",source_sha256="",original_pdf_path="",
             pdf_page_1based="",row_index="",draft_id="",source_machine_image="",
             machine_item_name="",machine_unit="",machine_quantity="",
             machine_unit_price="",machine_amount="",arithmetic_status="",
             risk_flags="NO_MACHINE_ROWS_AVAILABLE",
             deterministic_sample_sha256="",source_item_name_verified="UNREVIEWED",
             source_unit_verified="UNREVIEWED",source_quantity_verified="UNREVIEWED",
             source_unit_price_verified="UNREVIEWED",source_amount_verified="UNREVIEWED",
             source_ocr_not_separately_printed_fields="",
             reviewed_original_pdf_image="FALSE",human_signoff="FALSE",
             reviewer_notes="All printed lines still need page-ledger visual checking")]
    con.close()
    OUT.mkdir(parents=True,exist_ok=True)
    write_csv(PAGES,page_rows);write_csv(FIELDS,audit)
    metadata=dict(status="UNSCORED_REVIEW_SHEETS_READY_NOT_SOURCE_VERIFIED",
       prepared_utc=datetime.now(timezone.utc).isoformat(),
       page_count=len(page_rows),candidate_machine_drafts=len(candidates),
       deterministic_sample_count=len(selected_rows),
       original_source_visual_review_completed=False,
       actual_field_accuracy=None,actual_line_level_recall=None,
       human_approval_count=0,
       selection_sha256=sha256(MANIFEST),rules_sha256=sha256(RULES),
       page_review_sha256=sha256(PAGES),sample_sha256=sha256(FIELDS))
    METADATA.write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(metadata,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

"""V5 isolated post-blind repair replay. NEVER modify original/V4/production DB."""
from __future__ import annotations
import hashlib,json,shutil,sqlite3
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import DATA,ROOT,sha256,store_page,has_minimum_price_fields
from pdf_ocr_table import reconstruct
from pdf_ocr_v5_specialized import annual_service_multifactor

V4=DATA/"blind100-repair-v4-20261016"
V5=DATA/"blind100-repair-v5-20261016"
SRC=V4/"machine-drafts-replay.sqlite3"
DST=V5/"machine-drafts-replay.sqlite3"
REPORT=V5/"repair-replay-comparison.json"
FIRST=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
TARGET=[("F3315",2,1),("F1519",1,5),("F3154",1,1),
        ("F3518",1,6),("F3518",2,5)]

def run():
    if DST.exists() or REPORT.exists():
        raise RuntimeError("V5 immutable replay already exists. Do not overwrite evidence.")
    oldhash=sha256(SRC);blind_hash=sha256(FIRST)
    db=sqlite3.connect(SRC.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    db.row_factory=sqlite3.Row
    before=dict(pages=db.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
        rows=db.execute("select count(*) from machine_row_drafts").fetchone()[0],
        structured=db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
    assert before==dict(pages=412,rows=872,structured=139)
    bundles=[]
    for sid,page,expected in TARGET:
        pg=db.execute("select * from machine_page_checkpoint where source_id=? and page_number=?",(sid,page)).fetchone()
        doc=db.execute("select * from source_documents where primary_source_id=?",(sid,)).fetchone()
        assert pg and doc and pg["status"]=="REVIEW_REQUIRED" and pg["draft_count"]==0
        assert sha256(ROOT/doc["source_path"])==doc["sha"]
        ocr_path=Path(pg["ocr_json"]);image_path=Path(pg["image_path"])
        assert ocr_path.is_file() and image_path.is_file()
        ocr_sha=sha256(ocr_path);image_sha=sha256(image_path)
        ocr=json.loads(ocr_path.read_text(encoding="utf8"))
        previous_sha=None;previous_path=None
        if sid=="F3518" and page==2:
            previous=db.execute("select ocr_json from machine_page_checkpoint where source_sha256=? and source_id=? and page_number=1",(doc["sha"],sid)).fetchone()
            assert previous and previous[0]
            previous_path=Path(previous[0])
            assert previous_path.is_file()
            previous_sha=sha256(previous_path)
            details,notes=annual_service_multifactor(ocr,
                header_ocr=json.loads(previous_path.read_text(encoding="utf8")),
                image_path=image_path,image_sha256=image_sha)
        else:
            details,notes=reconstruct(ocr,image_path=image_path,image_sha256=image_sha)
        if len(details)!=expected:
            raise ValueError(f"V5 source row count mismatch: {sid} p{page}: {len(details)} vs {expected}")
        if sid=="F3315":
            assert all(has_minimum_price_fields(r) and r["arithmetic_status"]=="PASS" for r in details)
        else:
            assert all(not has_minimum_price_fields(r) for r in details)
        if sid=="F3518":
            assert all(r["evidence"]["source_multi_factor_check"]=="PASS"
                       and r["arithmetic_status"]=="NOT_EVALUATED" for r in details)
        for entry in details:
            ev=entry["evidence"]
            ev.update(source_sha256=doc["sha"],source_id=sid,
                source_path=doc["source_path"],page_number=page,
                image_path=str(image_path),image_sha256=image_sha,
                ocr_json=str(ocr_path),OCR_used=True,
                ocr_model="PRESERVED_SOURCE_OCR_REPLAY_NO_FRESH_INFERENCE",
                v5_seen_regression=True,visual_verified=False,field_binding_verified=False)
            if previous_path:
                ev.update(prior_same_source_page_number=1,
                          prior_page_ocr_json=str(previous_path),
                          prior_page_ocr_sha256=previous_sha,
                          continuation_header_inherited_not_guessed=True)
            ev["issues"]=list(ev.get("issues",[]))+["V5_SEEN_REPLAY_NOT_NEW_BLIND_OR_HUMAN_APPROVAL"]
            entry["binding_status"]="REVIEW_REQUIRED"
        info=dict(status=("STRUCTURED" if sid=="F3315" else "REVIEW_REQUIRED"),
            rows=details,method=pg["method"],
            native_text_chars=pg["native_text_chars"],
            image_path=str(image_path),image_sha256=image_sha,
            ocr_json=str(ocr_path),elapsed_ms=pg["elapsed_ms"],
            review_reason=json.dumps(notes,ensure_ascii=False))
        bundles.append((dict(id=sid,sha=doc["sha"],rel=doc["source_path"]),
                        page,info,int(pg["attempts"])+1,ocr_sha,image_sha,previous_sha))
    db.close()
    V5.mkdir(parents=True,exist_ok=True)
    shutil.copy2(SRC,DST)
    conn=sqlite3.connect(DST);conn.execute("pragma foreign_keys=on")
    changes=[]
    try:
        for source,page,info,attempts,ocr_hash,img_hash,prior_hash in bundles:
            store_page(conn,source,page,info,attempts)
            assert sha256(Path(info["ocr_json"]))==ocr_hash
            assert sha256(Path(info["image_path"]))==img_hash
            rows=conn.execute("select count(*) from machine_row_drafts where source_id=? and page_number=?",
                              (source["id"],page)).fetchone()[0]
            assert rows==len(info["rows"])
            changes.append(dict(source_id=source["id"],page=page,
                old_drafts=0,new_drafts=rows,new_status=info["status"],
                original_ocr_sha256=ocr_hash,original_image_sha256=img_hash,
                preceding_same_pdf_page_ocr_sha256=prior_hash,
                all_rows_machine_review=True))
        after=dict(pages=conn.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
           rows=conn.execute("select count(*) from machine_row_drafts").fetchone()[0],
           structured=conn.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
        assert after==dict(pages=412,rows=890,structured=140),after
        assert conn.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert conn.execute("pragma foreign_key_check").fetchall()==[]
        assert conn.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        assert conn.execute("select count(*) from machine_row_drafts where review_status!='REVIEW_REQUIRED' and review_status!='PENDING_VISUAL'").fetchone()[0]==0
        conn.close()
        assert sha256(SRC)==oldhash and sha256(FIRST)==blind_hash
        result=dict(completed_utc=datetime.now(timezone.utc).isoformat(),
           status="SEEN_SOURCE_REPAIR_V5_PASS_NO_BUSINESS_APPROVAL",
           preceding_V4_source_database_sha256_unchanged=oldhash,
           frozen_first_blind_database_sha256_unchanged=blind_hash,
           V5_database_path=str(DST),V5_database_sha256=sha256(DST),
           parser_code_sha256={name:sha256(ROOT/name) for name in (
               "scripts/pdf_ocr_v5_specialized.py","scripts/pdf_ocr_table.py",
               "scripts/pdf_field_binding.py","scripts/run_pdf_corpus_full.py",
               "scripts/pdf_ocr_layout_advanced.py")},
           before=before,after=after,changed_pages=changes,
           first_original_blind_quality_score_still="227/250=90.8%",
           price_release_approval_count=0,
           no_fabricated_standard_quantity_in_annual_service=True,
           no_unprinted_unit_in_maintenance_and_equipment=True,
           annual_service_printed_values_partial_only=True)
        REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        conn.close()
if __name__=="__main__":run()

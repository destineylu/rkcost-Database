"""Isolated post-blind V7 experiment. Source-pixel correction requires audit manifest.

Never overwrite original blind, V6 experiments, OCR, official price databases.
"""
from __future__ import annotations
import hashlib,json,shutil,sqlite3
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import DATA,ROOT,sha256,store_page,has_minimum_price_fields
from pdf_ocr_v7_verified import (
    carpet_area,floor_composite_rates,stamped_equipment_rate_without_qty,
    signage_component_rates)

V6=DATA/"blind100-repair-v6-20261016"
V7=DATA/"blind100-repair-v7-20261016"
SRC=V6/"machine-drafts-replay.sqlite3"
DST=V7/"machine-drafts-replay.sqlite3"
REPORT=V7/"repair-replay-comparison.json"
ORIGINAL=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
MANIFEST=V7/"qa-reports/source-unit-pixel-verification.json"
TARGET=[("F2886",1,2,carpet_area,"STRUCTURED"),
        ("F3042",1,3,floor_composite_rates,"REVIEW_REQUIRED"),
        ("F2919",1,1,stamped_equipment_rate_without_qty,"REVIEW_REQUIRED"),
        ("F1307",1,2,signage_component_rates,"REVIEW_REQUIRED")]
def run():
    if DST.exists() or REPORT.exists():raise RuntimeError("V7 evidence immutable replay exists")
    aud=json.loads(MANIFEST.read_text("utf8"))
    byid={x["source_id"]:x for x in aud["rows"]}
    sha_orig=sha256(ORIGINAL);sha_v6=sha256(SRC);sha_audit=sha256(MANIFEST)
    db=sqlite3.connect(SRC.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    db.row_factory=sqlite3.Row
    before=dict(pages=db.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
                rows=db.execute("select count(*) from machine_row_drafts").fetchone()[0],
                structured=db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
    assert before==dict(pages=412,rows=910,structured=142)
    items=[]
    for sid,pno,count,detector,status in TARGET:
        pg=db.execute("select * from machine_page_checkpoint where source_id=? and page_number=?",(sid,pno)).fetchone()
        doc=db.execute("select * from source_documents where primary_source_id=?",(sid,)).fetchone()
        assert pg and doc and pg["draft_count"]==0 and pg["status"]=="REVIEW_REQUIRED"
        assert sha256(ROOT/doc["source_path"])==doc["sha"]
        ocr=Path(pg["ocr_json"]);im=Path(pg["image_path"])
        assert ocr.is_file() and im.is_file()
        ocrsha=sha256(ocr);imsha=sha256(im)
        audit=byid.get(sid)
        if audit:
            assert audit["original_ocr_json_sha256"]==ocrsha
            assert audit["original_page_image_sha256"]==imsha
        kwargs=dict(image_path=im,image_sha256=imsha)
        if audit:kwargs["audit"]=audit
        records,notes=detector(json.loads(ocr.read_text("utf8")),**kwargs)
        if len(records)!=count:raise RuntimeError(f"V7 count mismatch {sid}: {len(records)} {notes}")
        if sid=="F2886":assert all(has_minimum_price_fields(r) and r["arithmetic_status"]=="PASS" for r in records)
        else:assert all(r["binding_status"]=="REVIEW_REQUIRED" for r in records)
        if sid=="F3042":assert all(r["quantity"] is None and r["amount"] is None for r in records)
        if sid=="F2919":assert records[0]["quantity"] is None and records[0]["amount"] is None
        if sid=="F1307":assert all(r["unit_price"] is None for r in records)
        for rec in records:
            ev=rec["evidence"]
            ev.update(source_sha256=doc["sha"],source_id=sid,source_path=doc["source_path"],
                page_number=pno,image_path=str(im),image_sha256=imsha,
                ocr_json=str(ocr),ocr_json_sha256=ocrsha,
                OCR_used=True,ocr_model="FROZEN_ORIGINAL_OCR_PLUS_SEPARATE_PIXEL_AUDIT",
                V7_seen_only=True,visual_verified=False,field_binding_verified=False,
                source_pixel_audit_manifest_sha256=(sha_audit if audit else None))
            ev["issues"]=list(ev.get("issues",[]))+["POST_BLIND_V7_EVIDENCE_NOT_PRICE_APPROVAL"]
            rec["binding_status"]="REVIEW_REQUIRED"
        info=dict(status=status,rows=records,method=pg["method"],
            native_text_chars=pg["native_text_chars"],
            image_path=str(im),image_sha256=imsha,ocr_json=str(ocr),
            elapsed_ms=pg["elapsed_ms"],
            review_reason=json.dumps(notes,ensure_ascii=False))
        items.append((dict(id=sid,sha=doc["sha"],rel=doc["source_path"]),
                pno,info,int(pg["attempts"])+1,ocrsha,imsha))
    db.close()
    V7.mkdir(parents=True,exist_ok=True)
    shutil.copy2(SRC,DST)
    out=sqlite3.connect(DST);out.execute("pragma foreign_keys=on")
    changes=[]
    try:
        for source,pno,info,attempts,ocrsha,imsha in items:
            store_page(out,source,pno,info,attempts)
            assert sha256(Path(info["ocr_json"]))==ocrsha
            assert sha256(Path(info["image_path"]))==imsha
            got=out.execute("select count(*) from machine_row_drafts where source_id=? and page_number=?",(source["id"],pno)).fetchone()[0]
            assert got==len(info["rows"])
            changes.append(dict(source_id=source["id"],page=pno,
                 old_rows=0,new_rows=got,page_status=info["status"],
                 source_ocr_sha256=ocrsha,source_image_sha256=imsha,
                 source_unit_correction_requires_human_approval=source["id"] in byid,
                 all_machine_drafts_review_only=True))
        after=dict(pages=out.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
            rows=out.execute("select count(*) from machine_row_drafts").fetchone()[0],
            structured=out.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
        assert after==dict(pages=412,rows=918,structured=143),after
        assert out.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not out.execute("pragma foreign_key_check").fetchall()
        assert out.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        out.close()
        assert sha256(ORIGINAL)==sha_orig and sha256(SRC)==sha_v6 and sha256(MANIFEST)==sha_audit
        result=dict(executed_utc=datetime.now(timezone.utc).isoformat(),
            status="V7_SEEN_SOURCE_PIXEL_ASSISTED_REPLAY_PASS_NOT_A_NEW_BLIND",
            baseline_v6_db_sha256_unchanged=sha_v6,original_blind_db_sha256_unchanged=sha_orig,
            source_unit_pixel_audit_sha256=sha_audit,
            v7_machine_db_path=str(DST),v7_db_sha256=sha256(DST),
            code_sha256={f:sha256(ROOT/f) for f in
                ("scripts/pdf_ocr_v7_verified.py","scripts/pdf_ocr_table.py",
                 "scripts/run_pdf_corpus_full.py","scripts/pdf_field_binding.py")},
            before=before,after=after,changed_pages=changes,
            original_blind_accuracy_unchanged="227/250=90.8%",
            output_all_machine_draft=True,business_price_approvals=0,
            post_repair_new_source_field_accuracy="NOT_TESTED")
        REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:out.close()
if __name__=="__main__":run()

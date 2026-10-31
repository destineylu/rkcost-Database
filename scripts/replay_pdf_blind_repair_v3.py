"""V3 conservative post-blind replay, based on isolated V2 DB.

Never touches the frozen 100-page source DB, V2 replay or business prices.
Three page replacements only, using frozen OCR JSON and previously cached
correct-orientation source evidence. No model generation, no computed prices.
"""
from __future__ import annotations
import hashlib,json,sqlite3,shutil
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import DATA,ROOT,store_page,has_minimum_price_fields,sha256, \
    scored_orientation_candidate,choose_orientation_candidate
from pdf_ocr_table import reconstruct

BASE=DATA/"blind100-repair-v2-20261016"
V3=DATA/"blind100-repair-v3-20261016"
SRC=BASE/"machine-drafts-replay.sqlite3"
DST=V3/"machine-drafts-replay.sqlite3"
REPORT=V3/"repair-replay-comparison.json"
BLIND=DATA/"full-corpus-machine-01"
ROT=BLIND/"qa-reports/rotated-ocr/F3272-p1-rotated-cw270.json"
RIMG=ROT.with_suffix(".jpg")
TARGET=[("F3357",1),("F3357",2),("F3272",1)]

def run():
    if DST.exists() or REPORT.exists():
        raise RuntimeError("V3 immutable replay exists, do not overwrite")
    assert SRC.exists() and ROT.exists() and RIMG.exists()
    src_hash=sha256(SRC)
    main=BLIND/"machine-drafts.sqlite3"
    frozen_hash=sha256(main)
    con=sqlite3.connect(SRC.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    con.row_factory=sqlite3.Row
    before=dict(pages=con.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
        rows=con.execute("select count(*) from machine_row_drafts").fetchone()[0],
        structured=con.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
    pages=[]
    originals={}
    for sid,pno in TARGET:
        row=con.execute("select * from machine_page_checkpoint where source_id=? and page_number=?",(sid,pno)).fetchone()
        doc=con.execute("select * from source_documents where primary_source_id=?",(sid,)).fetchone()
        if not row or not doc:raise RuntimeError(f"Missing frozen page: {sid} p{pno}")
        if row["draft_count"]!=0 or row["status"]!="REVIEW_REQUIRED":
            raise RuntimeError("Expected original zero-row review page")
        assert sha256(ROOT/doc["source_path"])==doc["sha"]
        ocr=Path(row["ocr_json"])
        img=Path(row["image_path"])
        rotation=0
        if sid=="F3272":
            current=json.loads(ocr.read_text(encoding="utf8"))
            target=json.loads(ROT.read_text(encoding="utf8"))
            scores={0:scored_orientation_candidate(current)[0],
                    90:(0,0),270:scored_orientation_candidate(target)[0]}
            # The actual existing 90-degree OCR evidence must be checked
            # before asserting that the automatic orientation is unique.
            other=ROT.with_name("F3272-p1-rotated-cw90.json")
            assert other.is_file()
            scores[90]=scored_orientation_candidate(json.loads(other.read_text(encoding="utf8")))[0]
            chosen,why=choose_orientation_candidate(scores)
            if chosen!=270 or scores[270]!=(4,4):
                raise RuntimeError(f"270-degree proof lost: {scores}, {chosen}, {why}")
            ocr=ROT
            img=RIMG
            rotation=270
        assert ocr.is_file() and img.is_file()
        ocr_hash=sha256(ocr);img_hash=sha256(img)
        records,issues=reconstruct(json.loads(ocr.read_text(encoding="utf8")),
                                  image_path=img,image_sha256=img_hash)
        assert len(records)==(4 if sid!="F3357" else (4 if pno==1 else 13))
        for rec in records:
            rec["binding_status"]="REVIEW_REQUIRED"
            ev=rec["evidence"]
            ev.update(source_sha256=doc["sha"],source_id=sid,
                      source_path=doc["source_path"],page_number=pno,
                      image_path=str(img),image_sha256=img_hash,
                      ocr_json=str(ocr),OCR_used=True,
                      ocr_rotation_degrees_clockwise=rotation,
                      method="OCR_REPAIR_V3_EXPLICIT_SOURCE_EVIDENCE",
                      repair_phase="SEEN_COHORT_V3_NOT_BLIND",
                      visual_verified=False,field_binding_verified=False)
            ev["issues"]=list(ev.get("issues",[]))+[
                "POST_BLIND_SEEN_COHORT_REPLAY_NO_HUMAN_APPROVAL"]
        info=dict(status="STRUCTURED" if any(has_minimum_price_fields(x) for x in records)
                  else "REVIEW_REQUIRED",rows=records,
                  method=(f"OCR:ROTATED_CW{rotation}_CACHE_POST_BLIND_V3" if rotation
                          else str(row["method"])),
                  native_text_chars=row["native_text_chars"],
                  image_path=str(img),image_sha256=img_hash,ocr_json=str(ocr),
                  review_reason=json.dumps(issues,ensure_ascii=False),
                  elapsed_ms=row["elapsed_ms"])
        source=dict(id=sid,sha=doc["sha"],rel=doc["source_path"])
        pages.append((source,pno,info,int(row["attempts"])+1,dict(row),ocr_hash,img_hash))
    con.close()
    V3.mkdir(parents=True,exist_ok=True)
    shutil.copy2(SRC,DST)
    db=sqlite3.connect(DST);db.execute("pragma foreign_keys=ON")
    diffs=[]
    try:
        for source,pno,info,attempts,original,ocr_hash,img_hash in pages:
            store_page(db,source,pno,info,attempts)
            c=db.execute("select count(*) from machine_row_drafts where page_key=?",
                         (original["page_key"],)).fetchone()[0]
            assert c==len(info["rows"])
            assert sha256(Path(info["ocr_json"]))==ocr_hash
            assert sha256(Path(info["image_path"]))==img_hash
            diffs.append(dict(source_id=source["id"],page=pno,
                    previous_rows=original["draft_count"],replay_rows=c,
                    previous_status=original["status"],replay_status=info["status"],
                    rotation=(270 if source["id"]=="F3272" else 0),
                    OCR_JSON_SHA256=ocr_hash,source_image_SHA256=img_hash,
                    no_price_promotion=True))
        after=dict(pages=db.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
            rows=db.execute("select count(*) from machine_row_drafts").fetchone()[0],
            structured=db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
        assert after["pages"]==before["pages"]
        assert after["rows"]==before["rows"]+sum(x["replay_rows"]-x["previous_rows"] for x in diffs)
        assert after==dict(pages=412,rows=854,structured=137),after
        integrity=db.execute("pragma integrity_check").fetchone()[0]
        fk=db.execute("pragma foreign_key_check").fetchall()
        assert integrity=="ok" and fk==[]
        assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        assert db.execute("select count(*) from machine_row_drafts where review_status not in ('PENDING_VISUAL','REVIEW_REQUIRED')").fetchone()[0]==0
        db.close()
        assert sha256(SRC)==src_hash and sha256(main)==frozen_hash
        report=dict(completed_utc=datetime.now(timezone.utc).isoformat(),
          purpose="SECOND_BATCH_POST_BLIND_SEEN_REGRESSION_NOT_NEW_BLIND",
          based_on_v2=str(SRC),v2_sha256_unchanged=src_hash,
          original_blind_database_sha256_unchanged=frozen_hash,
          v3_isolated_db=str(DST),v3_sha256=sha256(DST),
          parser_code_sha256={f:sha256(ROOT/f) for f in
             ("scripts/pdf_field_binding.py","scripts/pdf_ocr_table.py",
              "scripts/pdf_ocr_layout_advanced.py","scripts/pdf_composite_unit_rate.py",
              "scripts/run_pdf_corpus_full.py")},
          before=before,after=after,newly_extracted_details=sum(x["replay_rows"] for x in diffs),
          changed_pages=diffs,integrity_check=integrity,foreign_key_error_count=0,
          original_blind_score_unchanged=True,all_recovered_prices_are_machine_review=True)
        REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(report,ensure_ascii=False,indent=2))
    finally:
        db.close()

if __name__=="__main__":run()

"""V4 isolated replay after source-classification repair; original 100-page blind unchanged."""
from __future__ import annotations
import json,hashlib,sqlite3,shutil
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import ROOT,DATA,store_page,has_minimum_price_fields,sha256
from pdf_ocr_table import reconstruct

V3=DATA/"blind100-repair-v3-20261016"
V4=DATA/"blind100-repair-v4-20261016"
SRC=V3/"machine-drafts-replay.sqlite3"
DST=V4/"machine-drafts-replay.sqlite3"
REPORT=V4/"repair-replay-comparison.json"
ORIGINAL=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
TARGET=[("F3022",1,11),("F3292",1,7)]

def run():
    if DST.exists() or REPORT.exists():raise RuntimeError("V4 immutable replay already exists")
    assert SRC.is_file() and ORIGINAL.is_file()
    before_hash=sha256(SRC);orig_hash=sha256(ORIGINAL)
    reader=sqlite3.connect(SRC.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    reader.row_factory=sqlite3.Row
    before=dict(pages=reader.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
        rows=reader.execute("select count(*) from machine_row_drafts").fetchone()[0],
        structured=reader.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
    assert before==dict(pages=412,rows=854,structured=137)
    plans=[]
    for sid,page,count in TARGET:
        checkpoint=reader.execute("select * from machine_page_checkpoint where source_id=? and page_number=?",(sid,page)).fetchone()
        doc=reader.execute("select * from source_documents where primary_source_id=?",(sid,)).fetchone()
        assert checkpoint and doc and checkpoint["status"]=="REVIEW_REQUIRED" and checkpoint["draft_count"]==0
        assert sha256(ROOT/doc["source_path"])==doc["sha"]
        ocr=Path(checkpoint["ocr_json"])
        img=Path(checkpoint["image_path"])
        assert ocr.is_file() and img.is_file()
        ocrsha=sha256(ocr);imgsha=sha256(img)
        details,reasons=reconstruct(json.loads(ocr.read_text(encoding="utf8")),
                                    image_path=img,image_sha256=imgsha)
        if len(details)!=count or reasons:raise RuntimeError(f"Wrong recovered V4 count {sid}: {len(details)} / {reasons}")
        if not all(x["arithmetic_status"]=="PASS" and
                   x["binding_status"]=="REVIEW_REQUIRED" and
                   has_minimum_price_fields(x) for x in details):
            raise RuntimeError(f"{sid} has non-independent priced evidence")
        for rec in details:
            ev=rec["evidence"]
            ev.update(source_sha256=doc["sha"],source_id=sid,
              source_path=doc["source_path"],page_number=page,
              image_path=str(img),image_sha256=imgsha,ocr_json=str(ocr),
              OCR_used=True,ocr_model="EXISTING_BLIND_CACHED_OCR_ONLY",
              post_blind_repair_v4=True,visual_verified=False,field_binding_verified=False)
            ev["issues"]=list(ev.get("issues",[]))+["SEEN_COHORT_V4_REPAIR_NOT_NEW_BLIND"]
            rec["binding_status"]="REVIEW_REQUIRED"
        info=dict(status="STRUCTURED",rows=details,method=checkpoint["method"],
          native_text_chars=checkpoint["native_text_chars"],image_path=str(img),
          image_sha256=imgsha,ocr_json=str(ocr),
          review_reason="SEEN_SOURCE_V4_EXPLICIT_PRINTED_HEADER_REPAIR",
          elapsed_ms=checkpoint["elapsed_ms"])
        plans.append((dict(id=sid,sha=doc["sha"],rel=doc["source_path"]),page,
                      info,int(checkpoint["attempts"])+1,ocrsha,imgsha))
    reader.close()
    V4.mkdir(parents=True,exist_ok=True)
    shutil.copy2(SRC,DST)
    db=sqlite3.connect(DST)
    db.execute("pragma foreign_keys=on")
    changes=[]
    try:
        for source,page,info,attempts,ocrsha,imgsha in plans:
            store_page(db,source,page,info,attempts)
            assert sha256(Path(info["ocr_json"]))==ocrsha
            assert sha256(Path(info["image_path"]))==imgsha
            changes.append(dict(source_id=source["id"],page=page,
                 previously_zero_rows=True,new_rows=len(info["rows"]),
                 original_ocr_sha256=ocrsha,source_image_sha256=imgsha,
                 all_records_review_required=True))
        after=dict(pages=db.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
           rows=db.execute("select count(*) from machine_row_drafts").fetchone()[0],
           structured=db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
        assert after==dict(pages=412,rows=872,structured=139),after
        integrity=db.execute("pragma integrity_check").fetchone()[0]
        fk=db.execute("pragma foreign_key_check").fetchall()
        assert integrity=="ok" and not fk
        assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        db.close()
        assert sha256(SRC)==before_hash and sha256(ORIGINAL)==orig_hash
        result=dict(completed_utc=datetime.now(timezone.utc).isoformat(),
          purpose="THIRD_BATCH_POST_BLIND_SEEN_SOURCE_REPLAY_NOT_NEW_BLIND",
          original_blind_db_unchanged_sha256=orig_hash,
          v3_db_unchanged_sha256=before_hash,
          v4_db=str(DST),v4_db_sha256=sha256(DST),
          code_sha256={n:sha256(ROOT/n) for n in (
             "scripts/pdf_field_binding.py","scripts/pdf_ocr_table.py",
             "scripts/pdf_ocr_layout_advanced.py","scripts/pdf_composite_unit_rate.py",
             "scripts/run_pdf_corpus_full.py")},
          before=before,after=after,changed_pages=changes,
          sqlite_integrity_check=integrity,foreign_key_errors=0,
          original_blind_score_untouched="90.8%",
          business_prices_promoted=0,
          status="ISOLATED_REPLAY_PASS_SOURCE_IMAGE_REVIEW_REQUIRED")
        REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        db.close()
if __name__=="__main__":run()

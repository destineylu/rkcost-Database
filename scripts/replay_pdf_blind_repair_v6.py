"""Isolated V6 replay of four *seen* frozen-100 pages.

Copies V5 machine DB into a NEW V6-only artifact; all source/production
and earlier experiment databases stay byte-identical. Never promotes price.
"""
from __future__ import annotations
import json,sqlite3,hashlib,shutil
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import DATA,ROOT,store_page,has_minimum_price_fields,sha256
from pdf_ocr_table import reconstruct

V5=DATA/"blind100-repair-v5-20261016"
V6=DATA/"blind100-repair-v6-20261016"
SRC=V5/"machine-drafts-replay.sqlite3"
DEST=V6/"machine-drafts-replay.sqlite3"
REPORT=V6/"repair-replay-comparison.json"
ORIGINAL=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
TARGET=[("F2945",1,3),("F2917",1,4),("F2874",1,3),("F1555",1,10)]

def run():
    if DEST.exists() or REPORT.exists():
        raise RuntimeError("V6 replay already exists; prevent overwrite")
    original_hash=sha256(ORIGINAL);v5_hash=sha256(SRC)
    ro=sqlite3.connect(SRC.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    ro.row_factory=sqlite3.Row
    before=dict(pages=ro.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
                rows=ro.execute("select count(*) from machine_row_drafts").fetchone()[0],
                structured=ro.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
    assert before==dict(pages=412,rows=890,structured=140),before
    steps=[]
    for sid,pno,expected in TARGET:
        cp=ro.execute("select * from machine_page_checkpoint where source_id=? and page_number=?",(sid,pno)).fetchone()
        doc=ro.execute("select * from source_documents where primary_source_id=?",(sid,)).fetchone()
        assert cp and doc and cp["draft_count"]==0 and cp["status"]=="REVIEW_REQUIRED"
        assert sha256(ROOT/doc["source_path"])==doc["sha"]
        ocr=Path(cp["ocr_json"]);img=Path(cp["image_path"])
        assert ocr.is_file() and img.is_file()
        ocr_hash=sha256(ocr);img_hash=sha256(img)
        rows,notes=reconstruct(json.loads(ocr.read_text(encoding="utf8")),
                               image_path=img,image_sha256=img_hash)
        assert len(rows)==expected,(sid,len(rows),notes)
        if sid in ("F2945","F1555"):
            assert all(has_minimum_price_fields(z) for z in rows)
        else:
            assert all(not has_minimum_price_fields(z) for z in rows)
        assert all(z["arithmetic_status"]=="PASS" and z["binding_status"]=="REVIEW_REQUIRED" for z in rows)
        for entry in rows:
            ev=entry["evidence"]
            ev.update(source_sha256=doc["sha"],source_id=sid,source_path=doc["source_path"],
                page_number=pno,image_path=str(img),image_sha256=img_hash,
                ocr_json=str(ocr),OCR_used=True,
                ocr_model="ORIGINAL_FROZEN_PPOCR_CACHE_ONLY",
                seen_source_v6_repair=True,visual_verified=False,field_binding_verified=False)
            ev["issues"]=list(ev.get("issues",[]))+["V6_SEEN_REGRESSION_NO_HUMAN_PRICE_APPROVAL"]
        info=dict(status="STRUCTURED" if sid in ("F2945","F1555") else "REVIEW_REQUIRED",
             rows=rows,method=cp["method"],native_text_chars=cp["native_text_chars"],
             image_path=str(img),image_sha256=img_hash,ocr_json=str(ocr),
             review_reason=json.dumps(notes,ensure_ascii=False),
             elapsed_ms=cp["elapsed_ms"])
        steps.append((dict(id=sid,sha=doc["sha"],rel=doc["source_path"]),pno,
                      info,int(cp["attempts"])+1,ocr_hash,img_hash))
    ro.close()
    V6.mkdir(parents=True,exist_ok=True)
    shutil.copy2(SRC,DEST)
    db=sqlite3.connect(DEST);db.execute("pragma foreign_keys=ON")
    changes=[]
    try:
        for source,pno,info,attempts,ocrhash,imghash in steps:
            store_page(db,source,pno,info,attempts)
            assert sha256(Path(info["ocr_json"]))==ocrhash
            assert sha256(Path(info["image_path"]))==imghash
            count=db.execute("select count(*) from machine_row_drafts where source_id=? and page_number=?",
                             (source["id"],pno)).fetchone()[0]
            assert count==len(info["rows"])
            changes.append(dict(source_id=source["id"],page=pno,previous_rows=0,
                 V6_rows=count,page_status=info["status"],
                 source_OCR_json_sha256=ocrhash,source_image_sha256=imghash,
                 all_machine_review=True))
        after=dict(pages=db.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
             rows=db.execute("select count(*) from machine_row_drafts").fetchone()[0],
             structured=db.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
        assert after==dict(pages=412,rows=910,structured=142),after
        assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert db.execute("pragma foreign_key_check").fetchall()==[]
        assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        assert db.execute("select count(*) from machine_row_drafts where review_status not in ('PENDING_VISUAL','REVIEW_REQUIRED')").fetchone()[0]==0
        db.close()
        assert sha256(SRC)==v5_hash and sha256(ORIGINAL)==original_hash
        result=dict(completed_utc=datetime.now(timezone.utc).isoformat(),
          status="ISOLATED_V6_SEEN_PAGE_REPLAY_PASS_NO_PRICE_RELEASE",
          frozen_100_page_blind_database_sha256_unchanged=original_hash,
          V5_database_sha256_unchanged=v5_hash,
          V6_database_path=str(DEST),V6_database_sha256=sha256(DEST),
          parser_sha256={name:sha256(ROOT/name) for name in
              ("scripts/pdf_ocr_v6_specialized.py","scripts/pdf_ocr_v5_specialized.py",
               "scripts/pdf_ocr_table.py","scripts/pdf_field_binding.py",
               "scripts/run_pdf_corpus_full.py")},
          before=before,after=after,changed_pages=changes,
          original_blind_first_unseen_accuracy="227/250=90.8%",
          source_row_line_level_recall_not_measured=True,
          no_official_unit_assumed_in_mixed_tax_or_metre_quote=True,
          no_bad_m2_OCR_corrected_without_source_image=True,
          business_prices_approved_or_promoted=0)
        REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        db.close()
if __name__=="__main__":run()

"""V8 isolated archive replay for source-verified 15-row annual service grid.

No original source/previous experiment/official database changes. No standard
quantity is inferred; fifteen rows remain non-STRUCTURED REVIEW_REQUIRED.
"""
from __future__ import annotations
import hashlib,json,sqlite3,shutil
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import DATA,ROOT,sha256,store_page,has_minimum_price_fields,\
 scored_orientation_candidate,choose_orientation_candidate
from pdf_ocr_table import reconstruct

V7=DATA/"blind100-repair-v7-20261016"
V8=DATA/"blind100-repair-v8-20261016"
ORIGINAL=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
SRC=V7/"machine-drafts-replay.sqlite3"
DST=V8/"machine-drafts-replay.sqlite3"
REPORT=V8/"repair-replay-comparison.json"
ROT=DATA/"blind100-repair-v3-20261016/qa-reports/rotated-ocr"
O90=ROT/"F3115-p1-rotated-cw90.json"
I90=O90.with_suffix(".jpg")
O270=ROT/"F3115-p1-rotated-cw270.json"
ORIG_OCR=DATA/"full-corpus-machine-01/ocr-json/b2bb4006e75d6acd82dc-p00001.json"

def run():
    if DST.exists() or REPORT.exists():raise RuntimeError("V8 immutable target already exists")
    assert all(x.is_file() for x in (ORIGINAL,SRC,O90,I90,O270,ORIG_OCR))
    sha0=sha256(ORIGINAL);sha7=sha256(SRC)
    c=sqlite3.connect(SRC.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    c.row_factory=sqlite3.Row
    cp=c.execute("select * from machine_page_checkpoint where source_id='F3115' and page_number=1").fetchone()
    doc=c.execute("select * from source_documents where primary_source_id='F3115'").fetchone()
    assert cp and doc and cp["status"]=="REVIEW_REQUIRED" and cp["draft_count"]==0
    assert sha256(ROOT/doc["source_path"])==doc["sha"]
    assert sha256(Path(cp["ocr_json"]))==sha256(ORIG_OCR)
    scores={}
    for angle,path in ((0,ORIG_OCR),(90,O90),(270,O270)):
        scores[angle]=scored_orientation_candidate(json.loads(path.read_text("utf8")))[0]
    winner,why=choose_orientation_candidate(scores)
    assert (winner,why)==(90,"PRINTED_COLUMNS_AND_ARITHMETIC_UNIQUE_WINNER"),(winner,why)
    image_hash=sha256(I90);ocr_hash=sha256(O90)
    rows,notes=reconstruct(json.loads(O90.read_text("utf8")),
                           image_path=I90,image_sha256=image_hash)
    assert len(rows)==15 and not notes
    assert all(not has_minimum_price_fields(r) and
               r["arithmetic_status"]=="NOT_EVALUATED" and
               r["evidence"]["independent_source_multifactor_arithmetic"]=="PASS"
               for r in rows)
    assert sum(int(r["amount"]) for r in rows)==53020
    for row in rows:
        e=row["evidence"]
        e.update(source_sha256=doc["sha"],source_id="F3115",
         source_path=doc["source_path"],page_number=1,
         image_path=str(I90),image_sha256=image_hash,
         ocr_json=str(O90),ocr_json_sha256=ocr_hash,
         unrotated_source_ocr_json=str(ORIG_OCR),
         unrotated_source_ocr_sha256=sha256(ORIG_OCR),
         OCR_used=True,ocr_rotation_degrees_clockwise=90,
         ocr_model="FROZEN_SOURCE_PPOCRV5_ROTATED_CW90",
         v8_seen_regression=True,visual_verified=False,
         field_binding_verified=False)
        e["issues"].append("V8_SOURCE_PRINTED_MULTIFACTOR_PENDING_HUMAN_NOT_NEW_BLIND")
        row["binding_status"]="REVIEW_REQUIRED"
    inf=dict(status="REVIEW_REQUIRED",rows=rows,method="OCR:ROTATED_CW90_CACHED_SOURCE",
       native_text_chars=cp["native_text_chars"],
       image_path=str(I90),image_sha256=image_hash,ocr_json=str(O90),
       elapsed_ms=cp["elapsed_ms"],
       review_reason=json.dumps(["V8_F3115_SOURCE_15_FACTOR_ROW_CHECK",
            "ANNUAL_3_FACTOR_NOT_STANDARD_QTY_MULTIPLIED_BY_UNIT_PRICE",
            "SOURCE_PRINTED_SUBTOTAL_RECONCILES_53020",
            "HUMAN_SIGNOFF_REQUIRED"],ensure_ascii=False))
    before=dict(pages=c.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
          rows=c.execute("select count(*) from machine_row_drafts").fetchone()[0],
          structured=c.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
    assert before==dict(pages=412,rows=918,structured=143)
    c.close()
    V8.mkdir(parents=True,exist_ok=True)
    shutil.copy2(SRC,DST)
    c=sqlite3.connect(DST)
    c.execute("pragma foreign_keys=on")
    try:
        store_page(c,dict(id="F3115",sha=doc["sha"],rel=doc["source_path"]),1,inf,int(cp["attempts"])+1)
        after=dict(pages=c.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
          rows=c.execute("select count(*) from machine_row_drafts").fetchone()[0],
          structured=c.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
        assert after==dict(pages=412,rows=933,structured=143),after
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not c.execute("pragma foreign_key_check").fetchall()
        assert c.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        assert c.execute("select count(*) from machine_row_drafts where source_id='F3115' and unit is not null").fetchone()[0]==0
        assert c.execute("select count(*) from machine_row_drafts where source_id='F3115' and quantity is not null").fetchone()[0]==0
        c.close()
        assert sha256(ORIGINAL)==sha0 and sha256(SRC)==sha7 and sha256(O90)==ocr_hash
        result=dict(completed_utc=datetime.now(timezone.utc).isoformat(),
          status="V8_ISOLATED_SEEN_ORIGINAL_SOURCE_ROTATED_ANNUAL_REPLAY_PASS",
          baseline_v7_db_sha256_unchanged=sha7,
          original_first_blind_db_sha256_unchanged=sha0,
          V8_machine_db=str(DST),V8_machine_db_sha256=sha256(DST),
          input_source_sha256=doc["sha"],
          rotated_source_ocr_90_sha256=ocr_hash,
          rotated_source_image_90_sha256=image_hash,
          source_page_normal_ocr_sha256=sha256(ORIG_OCR),
          rotation_scores=scores,rotation_selected_clockwise=90,
          parser_code_sha256={s:sha256(ROOT/s) for s in
              ("scripts/pdf_ocr_v8_rotated_annual.py","scripts/pdf_ocr_table.py",
               "scripts/run_pdf_corpus_full.py","scripts/pdf_field_binding.py")},
          before=before,after=after,added_rows=15,
          source_printed_annual_sum=53020,
          standard_quantity_synthesized=False,
          source_discounted_quote_excluded_from_line_amounts=True,
          new_source_unseen_blind_accuracy=None,
          official_approved_prices=0)
        REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:c.close()
if __name__=="__main__":run()

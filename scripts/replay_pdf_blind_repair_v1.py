"""Isolated post-blind repair replay (SEEN cohort, never blind again).

Makes a COPY of the machine DB and rebinds six source pages using exactly
their persisted OCR JSON. Protected production DB and original blind machine
DB are read-only. No OCR model rerun. No business approval.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,shutil,sqlite3
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import ROOT,DATA,store_page,has_minimum_price_fields,sha256
from pdf_ocr_table import reconstruct

ORIGINAL=DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
OUT_V1=DATA/"blind100-repair-v1-20261016"
OUT_V2=DATA/"blind100-repair-v2-20261016"
QA=DATA/"full-corpus-machine-01"/"qa-reports/blind-100-frozen-20261015/evaluation-results"
TARGET=[("F3529",1),("F3529",2),("F2957",2),("F3521",1),("F1535",1),("F1532",1)]
TARGET_V2=TARGET+[("F3541",1),("F3135",1),("F3057",1),("F1568",1),
                  ("F3536",1),("F3253",1)]


def run(*,version="v1"):
    if version not in ("v1","v2"):raise ValueError("Unknown replay version")
    out=OUT_V1 if version=="v1" else OUT_V2
    dest=out/"machine-drafts-replay.sqlite3"
    reportfile=out/"repair-replay-comparison.json"
    targets=TARGET if version=="v1" else TARGET_V2
    if dest.exists() or reportfile.exists():
        raise RuntimeError("Isolated repair replay already exists; do not overwrite. Preserve comparison.")
    pages={(x["source_id"],int(x["page"])):x
           for x in csv.DictReader((QA/"pages-100-review.csv").open(encoding="utf-8-sig"))}
    frozen=json.loads((QA.parent/"blind-100-selection.json").read_text(encoding="utf8"))
    frozenkeys={(x["source_id"],x["page_number"]) for x in frozen["rows"]}
    assert set(targets)<=frozenkeys
    oldhash=sha256(ORIGINAL)
    original=sqlite3.connect(ORIGINAL.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    original.row_factory=sqlite3.Row
    before=dict(
        pages=original.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
        rows=original.execute("select count(*) from machine_row_drafts").fetchone()[0],
        structured=original.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
    payloads=[]
    for sid,page in targets:
        x=pages[(sid,page)]
        key=x["source_sha256"]+":"+str(page)
        existing=original.execute("select * from machine_page_checkpoint where page_key=?",(key,)).fetchone()
        assert existing and existing["source_id"]==sid
        assert x["ocr_json"] and Path(x["ocr_json"]).is_file()
        d=original.execute("select * from source_documents where sha=?",(x["source_sha256"],)).fetchone()
        assert d and sha256(ROOT/d["source_path"])==d["sha"]
        ocr=Path(x["ocr_json"]);ocrsha=sha256(ocr)
        result,notes=reconstruct(json.loads(ocr.read_text(encoding="utf8")),
                                 image_path=existing["image_path"],
                                 image_sha256=existing["image_sha256"])
        for row in result:
            row["evidence"].update(source_sha256=d["sha"],source_id=sid,
                source_path=d["source_path"],page_number=page,
                image_path=existing["image_path"],image_sha256=existing["image_sha256"],
                ocr_json=str(ocr),OCR_used=True,ocr_model="CACHED_FROZEN_BLIND100",
                ocr_rotation_degrees_clockwise=0,
                post_blind_repair_v1=True,
                visual_verified=False,field_binding_verified=False,
                issues=row["evidence"].get("issues",[])+["SEEN_COHORT_REPAIR_NOT_BLIND_SCORE"])
            row["binding_status"]="REVIEW_REQUIRED"
        status="STRUCTURED" if any(has_minimum_price_fields(v) for v in result) else "REVIEW_REQUIRED"
        source=dict(id=sid,sha=d["sha"],rel=d["source_path"])
        outcome=dict(status=status,rows=result,method=existing["method"],
                     native_text_chars=existing["native_text_chars"],
                     image_path=existing["image_path"],image_sha256=existing["image_sha256"],
                     ocr_json=str(ocr),review_reason=json.dumps(notes,ensure_ascii=False))
        payloads.append((source,page,outcome,existing,ocrsha))
    original.close()
    out.mkdir(parents=True,exist_ok=True)
    shutil.copy2(ORIGINAL,dest)
    conn=sqlite3.connect(dest)
    conn.execute("pragma foreign_keys=ON")
    comparisons=[]
    try:
        for source,page,outcome,prior,ocrsha in payloads:
            oldrows=conn.execute("select count(*) from machine_row_drafts where page_key=?",
                     (prior["page_key"],)).fetchone()[0]
            store_page(conn,source,page,outcome,int(prior["attempts"])+1)
            updated=conn.execute("select count(*) from machine_row_drafts where page_key=?",
                          (prior["page_key"],)).fetchone()[0]
            assert updated==len(outcome["rows"])
            assert sha256(Path(prior["ocr_json"]))==ocrsha
            comparisons.append(dict(source_id=source["id"],page=page,
                 before_rows=oldrows,after_rows=updated,delta=updated-oldrows,
                 before_page_status=prior["status"],after_page_status=outcome["status"],
                 original_ocr_json=prior["ocr_json"],original_ocr_sha256=ocrsha,
                 every_result_stays_machine_review=True))
        after=dict(
            pages=conn.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
            rows=conn.execute("select count(*) from machine_row_drafts").fetchone()[0],
            structured=conn.execute("select count(*) from machine_page_checkpoint where status='STRUCTURED'").fetchone()[0])
        assert after["pages"]==before["pages"]
        assert after["rows"]==before["rows"]+sum(x["delta"] for x in comparisons)
        assert conn.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not conn.execute("pragma foreign_key_check").fetchall()
        assert conn.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        conn.close()
        assert sha256(ORIGINAL)==oldhash, "Original blind DB changed!"
        assert before==dict(pages=412,rows=787,structured=131),before
        expected_rows=(835 if version=="v1" else 833)
        assert after==dict(pages=412,rows=expected_rows,structured=134),after
        report=dict(run_utc=datetime.now(timezone.utc).isoformat(),
           version=version,code_sha256={
               f:sha256(ROOT/f) for f in ("scripts/pdf_ocr_table.py",
                   "scripts/pdf_field_binding.py","scripts/pdf_composite_unit_rate.py",
                   "scripts/run_pdf_corpus_full.py")},
           purpose="POST_BLIND_SEEN_REGRESSION_EXPERIMENT_NOT_A_NEW_BLIND_SCORE",
           original_db=str(ORIGINAL),original_db_sha256_before_and_after=oldhash,
           isolated_replay_db=str(dest),isolated_replay_db_sha256=sha256(dest),
           before=before,after=after,
           changed_pages=comparisons,
           original_100_page_blind_qa_untouched=True,
           original_ocr_json_untouched=True,
           no_formal_business_price_promotion=True,
           sqlite_integrity="ok",foreign_key_errors=0)
        reportfile.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(report,ensure_ascii=False,indent=2))
    finally:
        try:conn.close()
        except Exception:pass

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--v2",action="store_true",
                    help="Rebuild expanded 12-page seen-cohort comparison into a NEW isolated DB")
    args=ap.parse_args()
    run(version="v2" if args.v2 else "v1")

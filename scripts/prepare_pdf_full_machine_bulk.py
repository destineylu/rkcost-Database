"""Prepare an isolated full-corpus machine-only extraction with 512 seeded pages.

Copies existing experiment DB and imports frozen out-of-sample 100 completed
pages; DOES NOT modify either source DB, historical blind scores, or official
price database. One-time create-only. Fail closed on mismatched row schema or
source SHA/ID. The legacy machine rows are not price approvals.
"""
from __future__ import annotations
import hashlib,json,sqlite3,shutil,os
from pathlib import Path
from datetime import datetime,timezone
from run_pdf_corpus_full import ROOT,DATA,sha256,sources

NAME="machine-all-14265-bulk-20261017"
OUT=DATA/NAME
DB=OUT/"machine-drafts.sqlite3"
PREP=OUT/"seed-provenance.json"
SEEDA=DATA/"blind100-repair-v8-20261016/machine-drafts-replay.sqlite3"
SEEDB=DATA/"blind100-unseen-after-v8-20261016/run/machine-drafts.sqlite3"
SELECTION=DATA/"blind100-unseen-after-v8-20261016/selection.json"
RULES=DATA/"blind100-unseen-after-v8-20261016/evaluation-rules.json"

def run():
    if DB.exists() or PREP.exists():
        raise RuntimeError("Bulk machine database/provenance already exists: refusing overwrite")
    assert SEEDA.is_file() and SEEDB.is_file()
    source_index=sources()
    assert len(source_index)==1349 and sum(z["count"] for z in source_index.values())==14265
    hashes={str(p):sha256(p) for p in (SEEDA,SEEDB,SELECTION,RULES)}
    source_sha_set=set(source_index)
    a=sqlite3.connect(SEEDA.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    b=sqlite3.connect(SEEDB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    try:
        for name,con in (("V8",a),("UNSEEN",b)):
            assert con.execute("pragma integrity_check").fetchone()[0]=="ok",name
            assert not con.execute("pragma foreign_key_check").fetchall(),name
            assert con.execute("select count(*) from source_documents").fetchone()[0]==1349,name
            assert con.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0,name
        schema_tables=("source_documents","machine_page_checkpoint","machine_row_drafts")
        for table in schema_tables:
            ac=[r[1] for r in a.execute(f"pragma table_info({table})")]
            bc=[r[1] for r in b.execute(f"pragma table_info({table})")]
            assert ac==bc,("MISMATCH",table)
        pastkeys={r[0] for r in a.execute("select page_key from machine_page_checkpoint")}
        unseenkeys={r[0] for r in b.execute("select page_key from machine_page_checkpoint")}
        assert len(pastkeys)==412 and len(unseenkeys)==100
        assert not (pastkeys & unseenkeys),"Cross-study page overlap"
        for con in (a,b):
            for sha,source_id,page,path in con.execute(
                    "select cp.source_sha256,cp.source_id,cp.page_number,source_documents.source_path "
                    "from machine_page_checkpoint cp join source_documents on source_documents.sha=cp.source_sha256"):
                s=source_index[sha]
                assert sha in source_sha_set and source_id==s["id"] and 1<=page<=s["count"]
                assert path==s["rel"],(sha,source_id)
        expected_total_rows=933+68
        assert a.execute("select count(*) from machine_row_drafts").fetchone()[0]==933
        assert b.execute("select count(*) from machine_row_drafts").fetchone()[0]==68
    finally:a.close();b.close()
    OUT.mkdir(parents=True,exist_ok=True)
    shutil.copy2(SEEDA,DB)
    conn=sqlite3.connect(DB)
    conn.execute("pragma foreign_keys=on")
    try:
        conn.execute("attach database ? as fresh",(str(SEEDB.resolve()),))
        # Fresh source docs have the same source identity but different
        # progress/status; use existing master inventory, never overwrite.
        for table in ("machine_page_checkpoint","machine_row_drafts"):
            cols=[r[1] for r in conn.execute(f"pragma table_info({table})")]
            joined=",".join('"'+c+'"' for c in cols)
            with conn:
                conn.execute(f"insert into main.{table} ({joined}) select {joined} from fresh.{table}")
        conn.commit()
        conn.execute("detach database fresh")
        results=dict(checkpoints=conn.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
            drafts=conn.execute("select count(*) from machine_row_drafts").fetchone()[0],
            status=dict(conn.execute("select status,count(*) from machine_page_checkpoint group by status")))
        assert results["checkpoints"]==512 and results["drafts"]==1001,results
        assert conn.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not conn.execute("pragma foreign_key_check").fetchall()
        assert conn.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
        conn.close()
        assert all(sha256(Path(k))==v for k,v in hashes.items())
        state=dict(created_utc=datetime.now(timezone.utc).isoformat(),
            bulk_output_database=str(DB),bulk_initial_database_sha256=sha256(DB),
            input_hashes_sha256=hashes,
            full_unique_pdfs=1349,full_total_pages=14265,
            previously_done_unique_pages=512,
            previously_done_machine_drafts=1001,
            remaining_unprocessed_pages=13753,
            machine_only=True,all_prices_review_required=True,
            source_PDFs_unmodified=True,
            preserve_prior_blind_scores=True,
            source_date=str(ROOT),
            runner="scripts/run_pdf_corpus_full.py",
            planned_parameters=["--max-pages","100","--resume","--retry-errors",
                "--auto-orient","--ocr-on-unmatched","--ocr-scale","2.0"],
            stop_conditions=["free_disk_below_20GiB","no_progress_after_two_batches",
                             "sqlite_integrity_error","foreign_key_error",
                             "frozen_source_sha_mismatch"])
        PREP.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(dict(phase="FULL_MACHINE_ONLY_SEED_READY",**results,
            remaining_unprocessed_pages=13753,
            working_db=str(DB),source_dbs_unchanged=True),ensure_ascii=False,indent=2))
    finally:
        try:conn.close()
        except Exception:pass
if __name__=="__main__":run()

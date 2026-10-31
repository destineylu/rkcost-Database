"""Read-only status audit for frozen, unseen post-V8 100-PDF sample.

Before 100 completed pages this cannot emit a model accuracy score.
No source-page OCR or parser tuning occurs here.
"""
from __future__ import annotations
import hashlib,json,sqlite3
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import ROOT,DATA,sha256,sources,verified_page_selection
COHORT=DATA/"blind100-unseen-after-v8-20261016"
MANIFEST=COHORT/"selection.json"
RULES=COHORT/"evaluation-rules.json"
CODES=COHORT/"code-sha256.json"
SETTINGS=COHORT/"run-settings.json"
DB=COHORT/"run/machine-drafts.sqlite3"
STATUS=COHORT/"preflight-current.json"

def hashfile(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def run():
    for p in (MANIFEST,RULES,CODES,SETTINGS):
        seal=COHORT/("selection.sha256" if p==MANIFEST else p.stem+".sha256")
        assert p.is_file() and seal.is_file()
        assert seal.read_text("utf8").split()[0]==hashfile(p)
    selected=verified_page_selection(MANIFEST,sources())
    assert len(selected)==100
    code=json.loads(CODES.read_text("utf8"))
    assert all(sha256(ROOT/path)==digest for path,digest in code["code_files"].items())
    original=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
    v8=DATA/"blind100-repair-v8-20261016/machine-drafts-replay.sqlite3"
    assert sha256(original)==code["original_blind_db_sha256"]
    assert sha256(v8)==code["V8_machine_db_sha256"]
    db=sqlite3.connect(DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    pages=db.execute("select page_key,status from machine_page_checkpoint").fetchall()
    assert len(pages)<=100
    assert all(k in selected for k,st in pages)
    errors=sum(status=="ERROR" for k,status in pages)
    structured=sum(status=="STRUCTURED" for k,status in pages)
    reviewed=sum(status=="REVIEW_REQUIRED" for k,status in pages)
    drafts=db.execute("select count(*) from machine_row_drafts").fetchone()[0]
    assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
    assert not db.execute("pragma foreign_key_check").fetchall()
    assert db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]==0
    db.close()
    result=dict(verified_utc=datetime.now(timezone.utc).isoformat(),
       stage="FROZEN_FRESH_100_PDF_BLIND_RUNNING_NOT_YET_SCORED",
       frozen_pages=100,unique_PDF_sha_sources=100,
       attempted_pages=len(pages),not_yet_attempted=100-len(pages),
       error_pages=errors,structured_pages=structured,
       review_required_pages=reviewed,machine_draft_rows=drafts,
       selected_page_key_subset_valid=True,
       all_code_hashes_match_frozen_pre_run=True,
       fixed_rules_sha256=hashfile(RULES),
       selection_sha256=hashfile(MANIFEST),
       run_settings_sha256=hashfile(SETTINGS),
       actual_field_accuracy_score=None,
       actual_price_page_recall=None,
       ready_for_complete_100_page_source_review=(len(pages)==100 and errors==0),
       old_blind_database_unmodified=True,V8_database_unmodified=True,
       official_price_promotions=0)
    STATUS.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

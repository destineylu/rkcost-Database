"""Freeze completely UNSEEN 100-PDF, 100-page post-V8 source blind cohort.

Selection reads only the existing PDF inventory and historical checkpoint SHAs,
NEVER the contents of selected pages. Reproducible deterministic random strata:
60 filename price/quote class, 40 general class, exactly one page per PDF.
This is not OCR execution or a quality result.
"""
from __future__ import annotations
import csv,hashlib,json,random,sqlite3
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import DATA,ROOT,sources,quote_priority,sha256,verified_page_selection

OUT=DATA/"blind100-unseen-after-v8-20261016"
MANIFEST=OUT/"selection.json"
RULES=OUT/"evaluation-rules.json"
CODES=OUT/"code-sha256.json"
BASE=OUT/"source-blind-baseline.json"
FILES=(MANIFEST,RULES,CODES,BASE)
SEED=20261016
PROCESSDB=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"
V8DB=DATA/"blind100-repair-v8-20261016/machine-drafts-replay.sqlite3"
OLD=DATA/"full-corpus-machine-01/qa-reports/blind-100-frozen-20261015/blind-100-selection.json"
SCRIPT_FILES=(
 "scripts/run_pdf_corpus_full.py",
 "scripts/pdf_field_binding.py",
 "scripts/pdf_ocr_table.py",
 "scripts/pdf_composite_unit_rate.py",
 "scripts/pdf_ocr_layout_advanced.py",
 "scripts/pdf_ocr_v5_specialized.py",
 "scripts/pdf_ocr_v6_specialized.py",
 "scripts/pdf_ocr_v7_verified.py",
 "scripts/pdf_ocr_v8_rotated_annual.py",
)
def canonical(value):
    return json.dumps(value,ensure_ascii=False,indent=2,sort_keys=True).encode("utf8")
def filehash(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def freeze():
    if any(p.exists() for p in FILES) or (OUT/"selection.sha256").exists():
        raise RuntimeError("Unseen blind frozen files already exist; verify, do not overwrite")
    assert all((ROOT/p).is_file() for p in SCRIPT_FILES)
    assert PROCESSDB.exists() and V8DB.exists() and OLD.exists()
    a=sqlite3.connect(PROCESSDB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    b=sqlite3.connect(V8DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    original_seen={r[0] for r in a.execute("select distinct source_sha256 from machine_page_checkpoint")}
    v8_seen={r[0] for r in b.execute("select distinct source_sha256 from machine_page_checkpoint")}
    original_count=a.execute("select count(*) from machine_page_checkpoint").fetchone()[0]
    v8_count=b.execute("select count(*) from machine_page_checkpoint").fetchone()[0]
    a.close();b.close()
    assert original_count==v8_count==412
    seen=original_seen|v8_seen
    old={z["source_sha256"] for z in json.loads(OLD.read_text("utf8"))["rows"]}
    seen|=old
    index=list(sources().values())
    eligible=sorted((x for x in index if x["sha"] not in seen and x["count"]>=1),
                    key=lambda r:r["sha"])
    quote=[x for x in eligible if quote_priority(x)[0] in (0,1,2)]
    general=[x for x in eligible if quote_priority(x)[0] in (3,4)]
    if len(quote)<60 or len(general)<40:
        raise RuntimeError(f"Not enough unseen PDFs: price={len(quote)} other={len(general)}")
    rng=random.Random(SEED)
    rng.shuffle(quote)
    rng.shuffle(general)
    selected=quote[:60]+general[:40]
    rng.shuffle(selected)
    rows=[dict(source_id=s["id"],source_sha256=s["sha"],
               source_path=s["rel"],page_number=1,
               source_page_count=s["count"],
               stratum=("PRICE_QUOTE_BY_FILENAME" if quote_priority(s)[0]<=2
                        else "GENERAL_BY_FILENAME"))
          for s in selected]
    assert len(rows)==len({r["source_sha256"] for r in rows})==100
    assert all(r["source_sha256"] not in seen for r in rows)
    plan=dict(format="pdf-corpus-frozen-100-v1",
       frozen_at_utc=datetime.now(timezone.utc).isoformat(),
       frozen_after_phase="V8_CODE_AND_SEEN_COHORT_REPAIR",
       sample_seed=SEED,
       selection_strategy="DETERMINISTIC_SEEDED_SHUFFLE_ONLY_PDF_INVENTORY_FILENAMES",
       no_selected_pdf_contents_read=True,
       source_duplicate_cap=1,
       source_manifest_unique_pdf_count=len(index),
       historical_source_hash_exclusion_count=len(seen),
       expected_page_count=100,expected_source_count=100,
       source_file_name_strata=dict(price_quote=60,general=40),
       rows=rows)
    rules=dict(format="pdf-corpus-unseen-evaluation-v2",
       locked_before_running_or_reading_source_images=True,
       fields=["item_name","unit","quantity","unit_price","amount"],
       page_cohort_size=100,unique_pdf_sha_count=100,
       page_level_source_classification=[
           "PRICED_ITEM_DETAIL","STANDALONE_UNIT_RATE",
           "MULTIFACTOR_ANNUAL_SERVICE","COST_SUMMARY_ONLY",
           "COVER_OR_NONPRICE","SOURCE_IMAGE_UNREADABLE","OTHER"],
       line_level_assessment="Visually enumerate printed source item lines per original page, including zero-extraction pages; separate project qty/rate/amount from component or annual multifactor fees; report line-level recall and false bindings.",
       row_sample_n=50,row_sample_seed=SEED,
       sampling_rule="After execution choose up to 50 extracted rows deterministically by hash of SHA+page+row_index, max 2 per source; separately prioritize unusual price bases and page misses; human/AI original-pixel check not inferred from parser arithmetic.",
       field_labels={"C":"correct independent source value",
          "E":"wrong source bound value","M":"printed but missing",
          "N":"not independently printed","U":"not confidently legible"},
       scoring_denominator="C+E+M; exclude N and U but disclose counts",
       target_field_agreement_at_least=0.95,
       count_coverage_for_nonstandard_tariffs_separately=True,
       original_images_required_for_sample_check=True,
       no_formal_price_auto_approval=True,
       expansion_500_pages_permitted_automatically=False,
       requires_independent_approval_before_large_run=True,
       caution="A stage score must NOT be replaced by seen-cohort coverage or inferred from machine arithmetic; all source price context and item misses remain review-required.")
    codes=dict(frozen_utc=datetime.now(timezone.utc).isoformat(),
      code_files={p:sha256(ROOT/p) for p in SCRIPT_FILES},
      python_script_count=len(SCRIPT_FILES),
      V8_machine_db_sha256=sha256(V8DB),
      original_blind_db_sha256=sha256(PROCESSDB),
      source_checkpoint_csv_sha256=sha256(DATA/"source-checkpoint.csv"))
    baseline=dict(original_historical_checkpoints=original_count,
      prior_seen_pdf_shas=len(seen),
      original_historical_database_sha256=sha256(PROCESSDB),
      source_inventory_sha256=sha256(DATA/"source-checkpoint.csv"),
      V8_machine_db_sha256=sha256(V8DB),
      new_blind_test_already_run=False,
      new_unseen_price_field_accuracy=None,
      sample_selection_no_pdf_body_read=True)
    OUT.mkdir(parents=True,exist_ok=True)
    for p,content in ((MANIFEST,plan),(RULES,rules),(CODES,codes),(BASE,baseline)):
        p.write_bytes(canonical(content))
    (OUT/"selection.sha256").write_text(filehash(MANIFEST)+"  selection.json\n",encoding="utf8")
    for p in (RULES,CODES,BASE):
        (OUT/(p.stem+".sha256")).write_text(filehash(p)+"  "+p.name+"\n",encoding="utf8")
    print(json.dumps(dict(status="FROZEN_NOT_PROCESSED",
       selected=100,unique_pdf=100,quote_sources=60,general_sources=40,
       previous_processed_sha=len(seen),
       selection_sha256=filehash(MANIFEST),
       evaluation_sha256=filehash(RULES),
       code_manifest_sha256=filehash(CODES),
       selected_manifest=str(MANIFEST)),ensure_ascii=False,indent=2))

def verify():
    if not all(p.is_file() for p in FILES):raise RuntimeError("Frozen files missing")
    for p in FILES:
        f=(OUT/("selection.sha256" if p==MANIFEST else p.stem+".sha256"))
        assert f.is_file() and f.read_text("utf8").split()[0]==filehash(p)
    raw=json.loads(MANIFEST.read_text("utf8"))
    assert len(raw["rows"])==100 and len({x["source_sha256"] for x in raw["rows"]})==100
    verified_page_selection(MANIFEST,sources())
    codes=json.loads(CODES.read_text("utf8"))
    assert all(sha256(ROOT/p)==h for p,h in codes["code_files"].items())
    assert sha256(PROCESSDB)==codes["original_blind_db_sha256"]
    assert sha256(V8DB)==codes["V8_machine_db_sha256"]
    c=sqlite3.connect(V8DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    seen={z[0] for z in c.execute("select distinct source_sha256 from machine_page_checkpoint")}
    c.close()
    assert all(x["source_sha256"] not in seen for x in raw["rows"])
    print(json.dumps(dict(status="FROZEN_VERIFIED_NO_SELECTED_SOURCE_SEEN",
       pages=100,unique_sources=100,original_blind_database_unchanged=True,
       V8_database_unchanged=True,code_shas_match=True,
       selection_sha256=filehash(MANIFEST),
       actual_new_blind_attempts=0),ensure_ascii=False,indent=2))

if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--verify",action="store_true")
    args=ap.parse_args()
    verify() if args.verify else freeze()

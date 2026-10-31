"""Freeze the NEXT 100 never-before-seen PDF pages and evaluation rules.

No OCR, database mutation, or access to their future extracted rows.
Run once to create JSON; later calls verify the SAME immutable plan.
"""
from __future__ import annotations
import argparse,hashlib,json,sqlite3,random
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import ROOT,DATA,sources,quote_priority

WORK=DATA/"full-corpus-machine-01"
DB=WORK/"machine-drafts.sqlite3"
DEST=WORK/"qa-reports"/"blind-100-frozen-20261015"
MANIFEST=DEST/"blind-100-selection.json"
RULES=DEST/"blind-100-evaluation-rules.json"

def digest_bytes(raw:bytes):return hashlib.sha256(raw).hexdigest()

def canonical(obj):return json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2).encode("utf8")

def freeze():
    if MANIFEST.exists() or RULES.exists():
        raise RuntimeError("Blind plan already frozen; use --verify and never overwrite")
    c=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
    prior={r[0] for r in c.execute("select distinct source_sha256 from machine_page_checkpoint")}
    old_pages=c.execute("select count(*) from machine_page_checkpoint").fetchone()[0]
    c.close()
    all_sources=list(sources().values())
    eligible=sorted((x for x in all_sources if x["sha"] not in prior and x["count"]>0),
                    key=quote_priority)
    selected=[]
    for s in eligible:
        for page in range(1,min(s["count"],2)+1):
            selected.append(dict(source_id=s["id"],source_sha256=s["sha"],
                  page_number=page,source_path=s["rel"],source_page_count=s["count"]))
            if len(selected)==100:break
        if len(selected)==100:break
    if len(selected)!=100:raise RuntimeError("Insufficient new source pages")
    if any(x["source_sha256"] in prior for x in selected):raise RuntimeError("Selection not fresh")
    if len({(x["source_sha256"],x["page_number"]) for x in selected})!=100:
        raise RuntimeError("Duplicate page in blind selection")
    plan=dict(format="pdf-corpus-frozen-100-v1",
       frozen_at_utc=datetime.now(timezone.utc).isoformat(),
       source_manifest_unique_pdf_count=len(all_sources),
       source_manifest_pages=sum(x["count"] for x in all_sources),
       previously_processed_page_checkpoints=old_pages,
       previously_seen_source_sha_count=len(prior),
       selection_filters="priority=price-first; SHA never seen; max 2 pages per source",
       expected_page_count=100,
       expected_source_count=len({x["source_sha256"] for x in selected}),
       rows=selected)
    criteria=dict(format="pdf-corpus-blind-evaluation-v1",
       selection_file="blind-100-selection.json",
       frozen_before_processing=True,
       sample_seed=20261015,
       row_level_sample_target=50,
       row_level_sample_method="deterministic strata by OCR/native and arithmetic outcome; max 3 rows per source; capture all uncertain/risk strata; if fewer than 50 candidates, review all",
       page_level_sample_method="For all 100 selected pages classify true priced-table vs cover/summary vs unreadable vs other; record item-level missed rows where visible",
       fields=["item_name","unit","quantity","unit_price","amount"],
       labels={"C":"printed field equals machine field","E":"wrong bound field value",
               "M":"field printed but absent in machine","N":"not separately printed",
               "U":"source image not confidently readable"},
       report_denominator="C+E+M only; exclude N and U but report their counts",
       minimum_quality_targets=dict(
          no_auto_business_promotion=True,
          sqlite_integrity="ok",
          foreign_key_errors=0,
          severe_wrong_price_auto_approval=0,
          field_match_rate_goal=0.95,
          must_report_priced_page_recall_and_missed_rows=True,
          must_report_per_source_variation_and_review_required=True),
       acceptance_note="95% is a decision target, not an achieved estimate. Quality requires human/AI-assisted source-page checking and separate classification of price context.",
       evaluation_scope="new unrelated SHA sources only; no previously trained OCR-layout exception sources in frozen selection")
    DEST.mkdir(parents=True,exist_ok=True)
    MANIFEST.write_bytes(canonical(plan))
    RULES.write_bytes(canonical(criteria))
    (DEST/"selection.sha256").write_text(digest_bytes(MANIFEST.read_bytes())+"  blind-100-selection.json\n",encoding="utf8")
    (DEST/"evaluation-rules.sha256").write_text(digest_bytes(RULES.read_bytes())+"  blind-100-evaluation-rules.json\n",encoding="utf8")
    return {"status":"FROZEN","pages":len(selected),"distinct_pdf":plan["expected_source_count"],
            "previous_checkpoints":old_pages,"selected_manifest":str(MANIFEST),
            "manifest_sha256":digest_bytes(MANIFEST.read_bytes()),
            "evaluation_rules":str(RULES),"rules_sha256":digest_bytes(RULES.read_bytes()),
            "preview_first_five":[(x["source_id"],x["page_number"]) for x in selected[:5]]}

def verify():
    if not (MANIFEST.is_file() and RULES.is_file()):raise RuntimeError("Blind selection missing")
    for p,d in [(MANIFEST,DEST/"selection.sha256"),(RULES,DEST/"evaluation-rules.sha256")]:
        expected=d.read_text(encoding="utf8").split()[0]
        if digest_bytes(p.read_bytes())!=expected:
            raise RuntimeError(f"Frozen file modified: {p}")
    plan=json.loads(MANIFEST.read_text(encoding="utf8"))
    rules=json.loads(RULES.read_text(encoding="utf8"))
    index=sources();by_sha={x["sha"]:x for x in index.values()}
    keys=set()
    for row in plan["rows"]:
        doc=by_sha.get(row["source_sha256"])
        if not doc or doc["rel"]!=row["source_path"] or doc["id"]!=row["source_id"]:
            raise RuntimeError(f"Source changed after freeze: {row['source_id']}")
        if not 1<=row["page_number"]<=doc["count"]:raise RuntimeError("Page beyond PDF")
        key=(doc["sha"],row["page_number"])
        if key in keys:raise RuntimeError("Duplicate")
        keys.add(key)
    if len(keys)!=100 or plan["expected_page_count"]!=100:raise RuntimeError("Page count mismatch")
    if rules["selection_file"]!=MANIFEST.name:raise RuntimeError("Eval rule target mismatch")
    c=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
    already={r[0] for r in c.execute("select page_key from machine_page_checkpoint")}
    c.close()
    remaining=sum(f"{sha}:{page}" not in already for sha,page in keys)
    return {"status":"VERIFIED_UNCHANGED","frozen_page_count":len(keys),
            "pending_pages":remaining,"already_processed_in_frozen_plan":len(keys)-remaining,
            "distinct_sources":len({x[0] for x in keys}),
            "manifest_sha256":digest_bytes(MANIFEST.read_bytes()),
            "evaluation_sha256":digest_bytes(RULES.read_bytes())}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--verify",action="store_true")
    args=p.parse_args()
    print(json.dumps(verify() if args.verify else freeze(),ensure_ascii=False,indent=2))

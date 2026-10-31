"""Read-only audit of exactly the SHA-sealed blind 100-page cohort.

Preflight can be run before processing. After the batch, run normally to
write distinct QA outputs. The price samples are NOT human verified.
"""
from __future__ import annotations
import argparse,csv,json,sqlite3,random
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
from run_pdf_corpus_full import ROOT,DATA,sources,verified_page_selection
from freeze_pdf_blind_100 import MANIFEST,DEST,verify

DB=DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
OUT=DEST/"evaluation-results"

def run():
    ap=argparse.ArgumentParser()
    ap.add_argument("--preflight",action="store_true",help="Validate selection without requiring batch completion")
    ap.add_argument("--allow-partial",action="store_true",help="Write interim QA output even if fewer than 100 pages attempted")
    args=ap.parse_args()
    verify()
    plan=json.loads(MANIFEST.read_text(encoding="utf8"))
    selected=verified_page_selection(MANIFEST,sources())
    con=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
    con.row_factory=sqlite3.Row
    rowkeys=[]
    p_by_key={}
    for item in plan["rows"]:
        key=f"{item['source_sha256']}:{item['page_number']}"
        rowkeys.append(key)
        p=con.execute("select * from machine_page_checkpoint where page_key=?",(key,)).fetchone()
        if p is not None:p_by_key[key]=dict(p)
    if set(rowkeys)!=selected or len(rowkeys)!=100:raise RuntimeError("Frozen selection mismatch")
    ready=len(p_by_key)
    counts=Counter(p["status"] for p in p_by_key.values())
    summary={
        "frozen_page_count":100,"sources_selected":plan["expected_source_count"],
        "pages_attempted":ready,"pages_not_attempted":100-ready,
        "page_status":dict(counts),
        "new_cohort_error_pages":counts["ERROR"],
        "eligible_for_visual_review":ready==100 and not counts["ERROR"],
        "all_prices_machine_only":True,
        "evaluation_not_signed_by_human":True,
        "timestamp_utc":datetime.now(timezone.utc).isoformat(),
    }
    if args.preflight:
        print(json.dumps(summary,ensure_ascii=False,indent=2))
        con.close();return
    if ready!=100 and not args.allow_partial:
        raise SystemExit(f"BLIND_100_INCOMPLETE: {ready}/100 page checkpoints; run --preflight for status")
    if counts["ERROR"] and not args.allow_partial:
        raise SystemExit(f"BLIND_100_PAGE_ERRORS: {counts['ERROR']} source pages; resolve before final QA")
    rows=[]
    for key in rowkeys:
        p=p_by_key.get(key)
        if not p:continue
        for r in con.execute("select * from machine_row_drafts where page_key=?",(key,)):
            rows.append(dict(r))
    summary["machine_row_drafts"]=len(rows)
    summary["arithmetic_status"]=dict(Counter(x["arithmetic_status"] for x in rows))
    summary["machine_review_status"]=dict(Counter(x["review_status"] for x in rows))
    summary["ocr_native_routes"]=dict(Counter("OCR" if p["method"] and p["method"].startswith("OCR:") else "NATIVE"
                                                  for p in p_by_key.values()))
    summary["database_integrity"]=con.execute("pragma integrity_check").fetchone()[0]
    summary["foreign_key_error_count"]=len(con.execute("pragma foreign_key_check").fetchall())
    if summary["database_integrity"]!="ok" or summary["foreign_key_error_count"]:
        raise RuntimeError("Database integrity gate failed")
    OUT.mkdir(parents=True,exist_ok=True)
    by_key={k:row for k,row in zip(rowkeys,plan["rows"])}
    page_fields=["source_id","source_sha256","source_pdf","page","status","method",
                 "draft_count","review_reason","error","ocr_image","ocr_json",
                 "human_page_type","human_priced_rows_visible","human_missing_rows",
                 "visual_qa_comments","reviewer_identity"]
    with (OUT/"pages-100-review.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=page_fields);w.writeheader()
        for key in rowkeys:
            src=by_key[key];p=p_by_key.get(key,{})
            w.writerow(dict(source_id=src["source_id"],source_sha256=src["source_sha256"],
                source_pdf=str(ROOT/src["source_path"]),page=src["page_number"],
                status=p.get("status","NOT_ATTEMPTED"),method=p.get("method",""),
                draft_count=p.get("draft_count",0),review_reason=p.get("review_reason",""),
                error=p.get("error",""),ocr_image=p.get("image_path",""),
                ocr_json=p.get("ocr_json",""),human_page_type="",
                human_priced_rows_visible="",human_missing_rows="",
                visual_qa_comments="",reviewer_identity=""))
    # Reproducible and diverse sample, without changing its membership
    # when the reviewer later reports field correctness.
    groups=defaultdict(lambda:defaultdict(list))
    for r in rows:
        p=p_by_key[r["page_key"]]
        family="OCR" if p["method"] and p["method"].startswith("OCR:") else "NATIVE"
        groups[(family,r["arithmetic_status"])][r["source_id"]].append(r)
    rng=random.Random(20261015)
    for strata in groups.values():
        for choices in strata.values():rng.shuffle(choices)
    output=[]
    chosen_count=Counter()
    while len(output)<min(50,len(rows)):
        progressed=False
        for group in sorted(groups):
            source_choices=[s for s,v in groups[group].items() if v and chosen_count[s]<3]
            rng.shuffle(source_choices)
            if not source_choices:continue
            sid=source_choices[0]
            output.append(groups[group][sid].pop())
            chosen_count[sid]+=1
            progressed=True
            if len(output)>=50:break
        if not progressed:break
    sample_cols=["sample_id","source_id","source_sha256","source_pdf","page","method",
                 "item_name","unit","quantity","unit_price","amount",
                 "arithmetic_status","machine_review_status","original_evidence_json",
                 "ocr_image","ocr_json","visual_item_name","visual_unit",
                 "visual_quantity","visual_unit_price","visual_amount",
                 "visual_comments","human_business_approved"]
    with (OUT/"price-50-review.csv").open("w",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=sample_cols);w.writeheader()
        for i,r in enumerate(output,1):
            src=by_key[r["page_key"]];p=p_by_key[r["page_key"]]
            w.writerow(dict(sample_id=f"BLIND100-{i:03d}",
                source_id=r["source_id"],source_sha256=r["source_sha256"],
                source_pdf=str(ROOT/src["source_path"]),page=r["page_number"],
                method=p["method"],item_name=r["item_name"],unit=r["unit"],
                quantity=r["quantity"],unit_price=r["unit_price"],amount=r["amount"],
                arithmetic_status=r["arithmetic_status"],
                machine_review_status=r["review_status"],
                original_evidence_json=r["evidence_json"],ocr_image=p["image_path"],
                ocr_json=p["ocr_json"],visual_item_name="",visual_unit="",
                visual_quantity="",visual_unit_price="",visual_amount="",
                visual_comments="",human_business_approved="FALSE"))
    summary["row_samples_generated"]=len(output)
    summary["sample_distinct_sources"]=len(chosen_count)
    summary["price_field_accuracy_estimated"]=None
    summary["quoted_page_recall_measured"]=None
    (OUT/"machine-stage-metrics.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    print("ARTIFACT_DIRECTORY=",OUT)
    print("Samples have blank visual labels. Arithmetic PASS is NOT a visual sign-off.")
    con.close()

if __name__=="__main__":run()

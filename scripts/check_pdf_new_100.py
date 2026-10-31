"""Read-only QA scoped to the fresh-source 100-page cohort (checkpoint rowids 213-312).

Never assumes arithmetic PASS is visual confirmation. Sample CSV is a human
verification worklist, not a gold-label dataset; keep reviewer columns blank.
"""
from __future__ import annotations
import argparse,csv,json,random,sqlite3
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
WORK=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01"
QA=WORK/"qa-reports"/"new-source-100-20261015"


def run():
    ap=argparse.ArgumentParser()
    ap.add_argument("--start-rowid",type=int,default=213)
    ap.add_argument("--end-rowid",type=int,default=312)
    ap.add_argument("--sample",type=int,default=50)
    ap.add_argument("--seed",type=int,default=20261015)
    args=ap.parse_args()
    QA.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(f"file:{(WORK/'machine-drafts.sqlite3').as_posix()}?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    pages=[dict(r) for r in c.execute("""select rowid,* from machine_page_checkpoint
                                         where rowid between ? and ? order by rowid""",
                                        (args.start_rowid,args.end_rowid))]
    if len(pages)!=args.end_rowid-args.start_rowid+1:
        raise RuntimeError(f"Expected {args.end_rowid-args.start_rowid+1} pages, got {len(pages)}")
    paths={r["sha"]:dict(r) for r in c.execute("select * from source_documents")}
    earlier={r[0] for r in c.execute("select distinct source_sha256 from machine_page_checkpoint where rowid<?",(args.start_rowid,))}
    overlapping=len({p["source_sha256"] for p in pages}&earlier)
    if overlapping:raise RuntimeError(f"Not a fresh-source cohort; overlaps {overlapping} earlier sources")
    keymap={r["page_key"]:r for r in pages}
    rows=[]
    for p in pages:
        for r in c.execute("select * from machine_row_drafts where page_key=?",(p["page_key"],)):
            x=dict(r);x["evidence"]=json.loads(x["evidence_json"]);rows.append(x)
    page_statuses=Counter(p["status"] for p in pages)
    methods=Counter((p["method"] or "UNKNOWN").split(":")[0] for p in pages)
    arith=Counter(x["arithmetic_status"] for x in rows)
    review=Counter(x["review_status"] for x in rows)
    reasons=Counter()
    for p in pages:
        raw=p.get("review_reason") or ""
        if not raw:continue
        try:listed=json.loads(raw)
        except (TypeError,ValueError):listed=[raw]
        if not isinstance(listed,list):listed=[listed]
        for item in listed:
            if isinstance(item,dict):reasons[item.get("reason","UNKNOWN_ROW_ISSUE")]+=1
            else:reasons[str(item)]+=1
    risks=Counter()
    for x in rows:
        risks["missing_item"]+=not bool((x["item_name"] or "").strip())
        risks["missing_unit"]+=not bool(x["unit"])
        risks["missing_quantity"]+=not bool(x["quantity"])
        risks["missing_unit_price"]+=not bool(x["unit_price"])
        risks["missing_amount"]+=not bool(x["amount"])
        risks["arithmetic_needs_review"]+=x["arithmetic_status"] in ("MISMATCH","INVALID_NUMBER","NOT_EVALUATED")
    # Stratify by input route + arithmetic, round-robin across sources, max 3
    # per source, for a reproducible diverse QA worklist.
    rng=random.Random(args.seed)
    baskets=defaultdict(lambda:defaultdict(list))
    for x in rows:
        route="OCR" if (keymap[x["page_key"]]["method"] or "").startswith("OCR:") else "NATIVE"
        cls=x["arithmetic_status"]
        baskets[(route,cls)][x["source_id"]].append(x)
    for groups in baskets.values():
        for group in groups.values():rng.shuffle(group)
    counts=Counter()
    selected=[]
    strata=sorted(baskets)
    while len(selected)<min(args.sample,len(rows)):
        progressed=False
        for stratum in strata:
            groups=baskets[stratum]
            available=[sid for sid,v in groups.items() if v and counts[sid]<3]
            rng.shuffle(available)
            if not available:continue
            sid=available[0];item=groups[sid].pop()
            selected.append(item);counts[sid]+=1;progressed=True
            if len(selected)>=args.sample:break
        if not progressed:break
    fields=["sample_id","source_id","source_pdf","page","route","page_status",
            "item_name","unit","quantity","unit_price","amount","arithmetic_status",
            "machine_review_status","row_evidence","ocr_image","ocr_json",
            "human_name_and_spec_correct","human_unit_quantity_correct",
            "human_unit_price_amount_correct","human_vendor_stage_correct",
            "human_assessment","human_comments"]
    csvrows=[]
    for i,r in enumerate(selected,1):
        p=keymap[r["page_key"]]
        src=paths[r["source_sha256"]]
        e=r["evidence"]
        csvrows.append({
            "sample_id":f"QA100-{i:03d}","source_id":r["source_id"],
            "source_pdf":str(ROOT/src["source_path"]),"page":r["page_number"],
            "route":p["method"],"page_status":p["status"],
            "item_name":r["item_name"],"unit":r["unit"],"quantity":r["quantity"],
            "unit_price":r["unit_price"],"amount":r["amount"],
            "arithmetic_status":r["arithmetic_status"],
            "machine_review_status":r["review_status"],
            "row_evidence":json.dumps({
                "column_binding":e.get("column_binding"),"annual_frequency":e.get("annual_frequency"),
                "item_code":e.get("item_code"),"context":e.get("context"),
                "row_bbox":e.get("row_bbox"),"row_tokens":e.get("row_tokens"),
                "issues":e.get("issues"),"record_type":e.get("record_type")
            },ensure_ascii=False),
            "ocr_image":p["image_path"] or "","ocr_json":p["ocr_json"] or "",
            "human_name_and_spec_correct":"","human_unit_quantity_correct":"",
            "human_unit_price_amount_correct":"","human_vendor_stage_correct":"",
            "human_assessment":"","human_comments":""
        })
    with (QA/"price-row-50-to-review.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(csvrows)
    q_fields=["source_id","source_pdf","page","status","route","draft_count","review_reason","error","ocr_image","ocr_json","visual_page_status","human_comments"]
    with (QA/"review-pages.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=q_fields);writer.writeheader()
        for p in pages:
            if p["status"]=="STRUCTURED":continue
            writer.writerow({"source_id":p["source_id"],
                "source_pdf":str(ROOT/paths[p["source_sha256"]]["source_path"]),
                "page":p["page_number"],"status":p["status"],"route":p["method"],
                "draft_count":p["draft_count"],
                "review_reason":p["review_reason"],"error":p["error"],
                "ocr_image":p["image_path"] or "", "ocr_json":p["ocr_json"] or "",
                "visual_page_status":"","human_comments":""})
    report=dict(
        cohort_checkpoint_rowids=[args.start_rowid,args.end_rowid],
        cohort_pages=len(pages),
        cohort_distinct_source_sha=len({p["source_sha256"] for p in pages}),
        overlap_previously_processed_source_sha=overlapping,
        page_status=dict(page_statuses),
        page_route=dict(methods),
        machine_drafts=len(rows),
        arithmetic_status=dict(arith),
        review_status=dict(review),
        missing_field_risks=dict(risks),
        review_reason_counts=dict(reasons),
        sample_seed=args.seed,
        sample_rows=len(csvrows),
        sample_distinct_sources=len(counts),
        sample_verified_by_human=False,
        full_manifest_pages=sum(p["page_count"] for p in paths.values()),
        completed_checkpoints_total=c.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
        database_integrity=c.execute("pragma integrity_check").fetchone()[0],
        foreign_key_errors=len(c.execute("pragma foreign_key_check").fetchall()),
        no_business_price_promotion=True,
        generated_utc=datetime.now(timezone.utc).isoformat()
    )
    (QA/"metrics.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    c.close()


if __name__=="__main__":run()

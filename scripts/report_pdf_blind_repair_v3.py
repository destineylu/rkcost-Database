"""Freeze a read-only, per-page seen-cohort V3 repair audit and residual queue."""
from __future__ import annotations
import csv,hashlib,json,sqlite3
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data/pdf-corpus-full-completion-01"
BLIND=DATA/"full-corpus-machine-01"
V3=DATA/"blind100-repair-v3-20261016"
ORIG=BLIND/"machine-drafts.sqlite3"
REPLAY=V3/"machine-drafts-replay.sqlite3"
QA=BLIND/"qa-reports/blind-100-frozen-20261015/evaluation-results"
TYPES=QA/"source-image-audit-20261016/visual-page-100.csv"

def open_ro(path):
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    db.row_factory=sqlite3.Row
    return db

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def run():
    out=V3/"qa-reports"
    if (out/"v3-seen100-page-comparison.csv").exists() or (out/"v3-residual-priced-review.csv").exists():
        raise RuntimeError("V3 page audit exists; refuse to overwrite")
    beforehash=sha(ORIG);v3hash=sha(REPLAY)
    source=list(csv.DictReader((QA/"pages-100-review.csv").open(encoding="utf-8-sig",newline="")))
    classification={(r["source_id"],int(r["page"])):r for r in
                   csv.DictReader(TYPES.open(encoding="utf-8-sig",newline=""))}
    assert len(source)==100 and len(classification)==100
    original,post=open_ro(ORIG),open_ro(REPLAY)
    records=[];missing=[];stats=Counter()
    try:
        for s in source:
            sid,num=s["source_id"],int(s["page"])
            key=s["source_sha256"]+":"+str(num)
            old=original.execute("select status,draft_count from machine_page_checkpoint where page_key=?",(key,)).fetchone()
            new=post.execute("select status,draft_count from machine_page_checkpoint where page_key=?",(key,)).fetchone()
            assert old and new and old["draft_count"]==int(s["draft_count"])
            label=classification[(sid,num)]
            priced=label["source_image_page_type"]=="PRICED_DETAIL"
            classes=Counter(row[0] for row in post.execute(
                "select json_extract(evidence_json,'$.record_type') from machine_row_drafts where page_key=?",(key,)))
            data=dict(
                source_id=sid,page=num,source_sha256=s["source_sha256"],
                original_status=old["status"],original_drafts=old["draft_count"],
                v3_status=new["status"],v3_drafts=new["draft_count"],
                delta_drafts=new["draft_count"]-old["draft_count"],
                source_image_screen_type=label["source_image_page_type"],
                original_image_screen_confidence=label["confidence"],
                v3_price_detail_or_service_rows=sum(v for k,v in classes.items() if k not in ("UNIT_RATE_ONLY",)),
                v3_unit_rate_only_rows=classes["UNIT_RATE_ONLY"],
                still_zero_price_rows=priced and new["draft_count"]==0,
                source_pdf=s["source_pdf"],
                original_ocr_json=s["ocr_json"],
                source_image_available=bool(s.get("ocr_image") and Path(s["ocr_image"]).is_file()),
                source_screen_not_human_approval="TRUE")
            records.append(data)
            stats["pages"]+=1
            if priced:
                stats["screened_priced_detail_pages"]+=1
                if new["draft_count"]>0:stats["screened_priced_with_some_machine_evidence"]+=1
                else:
                    missing.append(data)
                    stats["screened_priced_still_zero_row"]+=1
                if new["status"]=="STRUCTURED":stats["screened_priced_structured"]+=1
                if new["draft_count"]>0 and new["status"]!="STRUCTURED":
                    stats["screened_priced_only_partial_or_unit_rate"]+=1
        assert len(records)==100
        assert stats["screened_priced_detail_pages"]==78
        assert stats["screened_priced_still_zero_row"]==34
        assert stats["screened_priced_structured"]==42
        assert stats["screened_priced_only_partial_or_unit_rate"]==2
        assert sha(ORIG)==beforehash and sha(REPLAY)==v3hash
        out.mkdir(parents=True,exist_ok=True)
        for name,dataset in (("v3-seen100-page-comparison.csv",records),
                             ("v3-residual-priced-review.csv",missing)):
            f=out/name
            with f.open("w",encoding="utf-8-sig",newline="") as stream:
                writer=csv.DictWriter(stream,fieldnames=list(records[0]))
                writer.writeheader();writer.writerows(dataset)
        result=dict(
            time_utc=datetime.now(timezone.utc).isoformat(),
            status="SEEN_COHORT_REPAIR_SCREENING_ONLY_NOT_NEW_BLIND",
            original_db_sha256=beforehash,
            v3_db_sha256=v3hash,
            source_page_classification="AI_ASSISTED_ORIGINAL_PAGE_IMAGE_SCREENING_NOT_HUMAN_SIGNOFF",
            page_metrics=dict(stats),
            estimated_priced_page_structured_coverage=round(
                stats["screened_priced_structured"]/stats["screened_priced_detail_pages"],4),
            estimated_pages_with_some_quoted_evidence=round(
                stats["screened_priced_with_some_machine_evidence"]/stats["screened_priced_detail_pages"],4),
            exact_source_row_recall=None,
            new_blind_accuracy=None,
            business_prices_promoted=0,
            original_blind_score_kept="227/250=90.8%",
            remaining_high_priority_ids=[
                "F3115","F2880","F3057","F3541","F1535","F1532"],
            next_step="Full-resolution visual and item-line enumeration of remaining screened 34 zero-row pages; independent new-source 100-page blind when corrections stable.")
        (out/"v3-residual-summary.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(result,ensure_ascii=False,indent=2))
    finally:
        original.close();post.close()

if __name__=="__main__":run()

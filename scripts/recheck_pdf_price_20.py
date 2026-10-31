"""Paired visual-evidence audit after fixing the 20 flagged rows.

Always compare with the SAME 50 pre-frozen source rows and the original
visual labels. Rows intentionally dropped as unpriced are counted as safe
rejections, NOT as five automatically-correct fields.

This is in-sample QA/regression, not an independent performance estimate.
"""
from __future__ import annotations
import csv,json,sqlite3,re
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
from pdf_field_binding import number

BASE=Path(__file__).resolve().parents[1]/"data/pdf-corpus-full-completion-01/full-corpus-machine-01"
QA=BASE/"qa-reports/new-source-100-20261015"
STAGE=QA/"price-fields-20-repair-20261015"
FIELDS=["item_name","unit","quantity","unit_price","amount"]

# Every proposed improvement has a printed image target captured in the
# ORIGINAL source row checks. No dictionary entries for unresolved fields.
FIXES={
 "QA100-001":{"unit":"台","quantity":"1"},
 "QA100-006":{"item_name":"contains:集成主板维修"},
 "QA100-008":{"unit":"盘","quantity":"3"},
 "QA100-009":{"unit":"台"},
 "QA100-015":{"unit":"台"},
 "QA100-018":{"quantity":"1","amount":"3500"},
 "QA100-022":{"amount":"5000"},
 "QA100-025":{"quantity":"5","amount":"32500"},
 "QA100-028":{"item_name":"contains:CPU维修"},
 "QA100-031":{"item_name":"措施费","amount":"9000"},
 "QA100-034":{"amount":"13509.2"},
 "QA100-037":{"amount":"400"},
 "QA100-040":{"item_name":"施工措施费","amount":"1000"},
 "QA100-043":{"item_name":"contains:供电模块维修"},
 "QA100-046":{"amount":"729"},
 "QA100-048":{"quantity":"5","amount":"5000"},
}
SAFE_UNPRICED={"QA100-004"}

def validates(value,expected):
    if value is None:return False
    v=re.sub(r"\s+","",value)
    if expected.startswith("contains:"):
        return re.sub(r"\s+","",expected.removeprefix("contains:")) in v
    if v==expected:return True
    return number(v) is not None and number(expected) is not None and number(v)==number(expected)


def run():
    saved=json.loads((STAGE/"frozen-50-machine-before.json").read_text(encoding="utf8"))
    if len(saved)!=50:raise RuntimeError("Frozen cohort is not 50 rows")
    with (QA/"visual-50-source-checked.csv").open(encoding="utf-8-sig",newline="") as f:
        visual={r["sample_id"]:r for r in csv.DictReader(f)}
    c=sqlite3.connect(f"file:{(BASE/'machine-drafts.sqlite3').as_posix()}?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    result=[]
    tally=Counter()
    for entry in saved:
        sid=entry["sample_id"]
        original=entry["fields"]
        r=c.execute("select * from machine_row_drafts where draft_id=?",(entry["draft_id"],)).fetchone()
        if sid in SAFE_UNPRICED:
            if r is not None:raise RuntimeError(f"Original unpriced row still emitted {sid}")
            exists=c.execute("""select count(*) from machine_row_drafts
                where source_id=? and page_number=? and item_name=?""",
                (entry["source_id"],entry["page"],original["item_name"])).fetchone()[0]
            if exists:raise RuntimeError(f"Unpriced row reappeared with different draft_id: {sid}")
            state="SAFELY_EXCLUDED_NO_PRINTED_PRICE"
            tally["safely_excluded"]+=1
            result.append(dict(sample_id=sid,source_id=entry["source_id"],page=entry["page"],
                 old_draft_id=entry["draft_id"],comparison_state=state,
                 baseline_field_codes="".join(entry["original_visual_markers"][k] for k in FIELDS),
                 post_field_codes="NOT_A_PRICED_ROW",old_fields=json.dumps(original,ensure_ascii=False),
                 new_fields=None,verified_improvement_fields="",fixed_count=0,reviewer_basis="AI_ASSISTED_SOURCE_IMAGES_NOT_HUMAN"))
            continue
        if r is None:
            raise RuntimeError(f"Previously-priced row disappeared unexpectedly: {sid}")
        new=dict(r)
        after=entry["original_visual_markers"].copy()
        actual_change={f for f in FIELDS if original[f]!=new[f]}
        expected_change=set(FIXES.get(sid,{}))
        if actual_change != expected_change:
            raise RuntimeError(f"Unexpected changed field(s) on {sid}: actual={actual_change} expected={expected_change}")
        for f,expected in FIXES.get(sid,{}).items():
            if after[f] not in ("E","M"):
                raise RuntimeError(f"Improvement attempted on previously correct/nonprinted field {sid}/{f}")
            if not validates(new[f],expected):
                raise RuntimeError(f"Expected printed source value not met on {sid}/{f}: {new[f]!r} != {expected!r}")
            after[f]="C"
            tally["corrected_fields"]+=1
        if any(after[f] in ("E","M") for f in FIELDS):
            state="REMAINING_FIELD_ISSUES"
            tally["remaining_issue_rows"]+=1
        elif any(before in ("E","M") for before in entry["original_visual_markers"].values()):
            state="CORRECTED_ORIGINAL_FIELD_ISSUES"
            tally["corrected_issue_rows"]+=1
        else:state="UNCHANGED_POSITIVE_OR_NONPRINTED"
        if any(entry["original_visual_markers"][f] in ("E","M") for f in FIELDS):
            tally["baseline_issue_rows_excluding_unpriced"]+=1
        tally["retained_paired_rows"]+=1
        for f in FIELDS:
            tally["before_"+entry["original_visual_markers"][f]]+=1
            tally["after_"+after[f]]+=1
        result.append(dict(sample_id=sid,source_id=entry["source_id"],page=entry["page"],
             old_draft_id=entry["draft_id"],comparison_state=state,
             baseline_field_codes="".join(entry["original_visual_markers"][k] for k in FIELDS),
             post_field_codes="".join(after[k] for k in FIELDS),
             old_fields=json.dumps({f:original[f] for f in FIELDS},ensure_ascii=False),
             new_fields=json.dumps({f:new[f] for f in FIELDS},ensure_ascii=False),
             verified_improvement_fields=";".join(sorted(expected_change)),
             fixed_count=len(expected_change),
             reviewer_basis="AI_ASSISTED_SOURCE_IMAGES_NOT_HUMAN"))
    c.close()
    with (STAGE/"paired-50-recheck.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(result[0]))
        w.writeheader();w.writerows(result)
    evaluable_before=sum(tally["before_"+k] for k in "CEM")
    evaluable_after=sum(tally["after_"+k] for k in "CEM")
    if evaluable_before!=evaluable_after:
        raise RuntimeError("The compared 49 rows do not share the same denominator")
    metrics={
       "same_frozen_original_sample_count":50,
       "paired_priced_rows":tally["retained_paired_rows"],
       "safely_excluded_originally_unpriced_rows":tally["safely_excluded"],
       "baseline_original_50_field_summary":{"C":214,"E":12,"M":17,"N":5,"U":2},
       "paired_49_baseline_field_summary":{k:tally["before_"+k] for k in "CEMNU"},
       "paired_49_after_field_summary":{k:tally["after_"+k] for k in "CEMNU"},
       "baseline_49_evaluable_accuracy":round(tally["before_C"]/evaluable_before,4),
       "after_49_evaluable_accuracy":round(tally["after_C"]/evaluable_after,4),
       "same_evaluable_field_denominator":evaluable_before,
       "source_image_verified_corrected_fields":tally["corrected_fields"],
       "issue_rows_corrected":tally["corrected_issue_rows"],
       "issue_rows_remaining":tally["remaining_issue_rows"],
       "notes":"In-sample paired source-image-assisted regression, not unbiased precision on new documents. Safe unpriced rejection is separate; no human sign-off.",
       "full_corpus_accuracy_estimate":None,
       "business_approved_count":0,
       "generated_at_utc":datetime.now(timezone.utc).isoformat()
    }
    (STAGE/"paired-50-metrics.json").write_text(json.dumps(metrics,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(metrics,ensure_ascii=False,indent=2))

if __name__=="__main__":run()

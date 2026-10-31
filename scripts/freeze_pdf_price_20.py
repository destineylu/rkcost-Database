"""Freeze draft IDs for source-image-checked 50 before a parser rebind.

This guarantees paired comparisons reference the SAME printed row and
prevent cherry-picking newly-created easier rows. Never touches price DBs.
"""
from __future__ import annotations
import csv,json,sqlite3
from pathlib import Path
from difflib import SequenceMatcher

BASE=Path(__file__).resolve().parents[1]/"data/pdf-corpus-full-completion-01/full-corpus-machine-01"
QA=BASE/"qa-reports/new-source-100-20261015"
STAGE=QA/"price-fields-20-repair-20261015"

def locate(row,candidates):
    if not candidates:return None,0
    def score(c):
        s=0
        for field,weight in [("item_name",4),("unit",2),("quantity",3),
                             ("unit_price",3),("amount",3)]:
            original=(row[field] or "").replace(" ","")
            current=(c[field] or "").replace(" ","")
            if original and current:
                s+=weight*(1 if original==current else
                           SequenceMatcher(None,original,current).ratio()*.5)
            elif not original and not current:s+=weight*.2
        try:
            a=json.loads(row["row_evidence"]).get("row_bbox")
            b=json.loads(c["evidence_json"]).get("row_bbox")
            if a and b:
                ay=(a[1]+a[3])/2;by=(b[1]+b[3])/2
                s+=3*max(0,1-abs(ay-by)/100)
        except (TypeError,KeyError,ValueError):
            pass
        return s
    match=max(candidates,key=score)
    return match,round(score(match),3)


def freeze():
    STAGE.mkdir(parents=True,exist_ok=True)
    with (QA/"visual-50-source-checked.csv").open(encoding="utf-8-sig",newline="") as f:
        baseline=list(csv.DictReader(f))
    con=sqlite3.connect(f"file:{(BASE/'machine-drafts.sqlite3').as_posix()}?mode=ro",uri=True)
    con.row_factory=sqlite3.Row
    saved=[]
    for row in baseline:
        choices=[dict(x) for x in con.execute(
            "select * from machine_row_drafts where source_id=? and page_number=?",
            (row["source_id"],int(row["page"])))]
        hit,score=locate(row,choices)
        if not hit or score<6.5:
            raise RuntimeError(f"Could not confidently bind frozen QA sample {row['sample_id']}: {score}")
        if any(x["draft_id"]==hit["draft_id"] for x in saved):
            raise RuntimeError(f"Duplicate draft matches two QA samples: {row['sample_id']}")
        saved.append(dict(sample_id=row["sample_id"],source_id=row["source_id"],
                          page=row["page"],draft_id=hit["draft_id"],
                          match_score=score,fields={f:hit[f] for f in
                                    ("item_name","unit","quantity","unit_price","amount",
                                     "arithmetic_status","review_status")},
                          evidence=json.loads(hit["evidence_json"]),
                          original_visual_markers={f:row["visual_"+f] for f in
                             ("item_name","unit","quantity","unit_price","amount")}))
    con.close()
    (STAGE/"frozen-50-machine-before.json").write_text(
         json.dumps(saved,ensure_ascii=False,indent=2),encoding="utf8")
    print("FROZEN_IDS",len(saved),"MIN_PAIR_SCORE",min(x["match_score"] for x in saved),
          "ISSUE_SAMPLES",[x["sample_id"] for x in saved
                 if any(v in ("E","M") for v in x["original_visual_markers"].values())])


if __name__=="__main__":freeze()

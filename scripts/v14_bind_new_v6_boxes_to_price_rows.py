"""V14 corroborate missed numeric lines by combining v5 original OCR tokens
with independent v6 detector+recognizer *new* boxes only.

Conservatively require: (a) at least one of Quantity, Rate, Amount from a
v6-detected-and-v6-recognized original image box, (b) complete independent
aligned column header, (c) same-row arithmetic, (d) not an original
primary-OCR triple on the same original PDF page.

Output evidence, not source truth, not a price to publish.
"""
from __future__ import annotations
import csv,json,re,sqlite3,hashlib
from collections import defaultdict,Counter
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal
from v14_zero_draft_1501_geometry_screen import check_page

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
MACHINE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/machine-drafts.sqlite3"
FIRST_DB=QA/"v14-zero-draft-1501-geometry/v14-geometry-checkpoint.sqlite3"
DET_DB=QA/"v14-independent-page-layout-1501/v14-independent-detector-1501.sqlite3"
SECOND=QA/"v14-independent-page-layout-1501/v14-new-independent-detected-region-v6-text.jsonl"
OUT=QA/"v14-independent-page-layout-1501"
NUM=re.compile(r"^\s*(?:[¥￥$]\s*)?[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.\d{1,4})?\s*$")
HEAD=re.compile(r"数量|工程量|Qty|Quantity|Rate|Price|单价|合价|金额|Amount",re.I)
def csv_write(p,rows):
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else ["source_id"],extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    tmp.replace(p)
def signed_number(s):
    try:return Decimal(str(s).replace(",","").replace("¥","").replace("￥","").strip())
    except Exception:return None
def run():
    with closing(sqlite3.connect("file:"+DET_DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        page_count=db.execute("SELECT count(*) FROM independent_page_detection WHERE status='DETECTION_DONE'").fetchone()[0]
        region_count=db.execute("SELECT coalesce(sum(new_region_count),0) FROM independent_page_detection").fetchone()[0]
        if page_count!=1501:raise ValueError("Full independent 1501-page V6 detector not completed")
    items=[json.loads(t) for t in SECOND.read_text("utf8").splitlines()]
    if len(items)!=region_count or len({x["region_key"] for x in items})!=region_count:
        raise ValueError("Independent second text recognition not complete; refuse to silently omit unrecognized source regions")
    with closing(sqlite3.connect("file:"+FIRST_DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        primaries={r[0]:json.loads(r[1]) for r in db.execute("SELECT page_key,evidence_json FROM page_checks")}
        if len(primaries)!=1501:raise ValueError("Primary OCR geometry pages missing")
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        checkpoints={r[0]:r[1:] for r in db.execute("""
         SELECT page_key,ocr_json,image_path,source_sha256,draft_count
         FROM machine_page_checkpoint WHERE draft_count=0
        """) if r[0] in primaries}
    groups=defaultdict(list)
    for i in items:groups[i["page_key"]].append(i)
    newcandidates=[];pages=Counter();reasons=Counter();total_tokens=0
    for pagekey,suspicious in groups.items():
        if pagekey not in primaries or pagekey not in checkpoints:
            raise ValueError("V6 new region not present in current high-risk page scope")
        jp,img,sha,drafts=checkpoints[pagekey]
        if drafts!=0:raise ValueError("Original machine row count changed")
        o=json.loads(Path(jp).read_text("utf8"))
        merged=dict(o)
        texts=list(o.get("rec_texts",[]))
        boxes=[list(b) for b in o.get("rec_boxes",[])]
        scores=list(o.get("rec_scores",[]))
        accepted_boxes=set()
        src={}
        for z in suspicious:
            if z["source_pdf_sha"]!=sha:raise ValueError("V6 new region source SHA mismatch")
            t=z["second_OCR_text"].strip()
            if z["second_OCR_score"]<.92 or not (NUM.fullmatch(t) or HEAD.search(t)):
                continue
            if z["text_risk"]=="SECOND_OCR_LOW_CONFIDENCE":continue
            bb=list(map(float,z["region_boxes"]))
            # Only an original V6 image detection+text result goes into
            # the supplementary token stream.
            if any(abs(bb[k]-float(b[k]))<2 for b in boxes for k in (0,1,2,3)) and (
                any(max(abs(bb[k]-float(b[k])) for k in range(4))<4 for b in boxes)):
                continue
            texts.append(t);boxes.append(bb);scores.append(float(z["second_OCR_score"]))
            accepted_boxes.add(tuple(bb))
            src[tuple(bb)]=z
        if not accepted_boxes:
            reasons["NO_HIGH_CONFIDENCE_V6_PRICE_OR_NUMBER_TOKENS"]+=1
            continue
        total_tokens+=len(accepted_boxes)
        merged["rec_texts"]=texts;merged["rec_boxes"]=boxes;merged["rec_scores"]=scores
        res=check_page(merged)
        previous=primaries[pagekey]["candidate_rows"]
        seen_previous=set()
        for p in previous:
            pboxes=json.loads(p["numeric_box_json"])
            seen_previous.add((p["quantity"],p["unit_price"],p["printed_amount"],
                tuple(round(v,1) for v in pboxes["amount"])))
        added_on_this_page=0
        for row in res["candidate_rows"]:
            pboxes=json.loads(row["numeric_box_json"])
            v6_used=[role for role,bb in pboxes.items() if tuple(bb) in accepted_boxes]
            if not v6_used:continue
            existing=any(row["quantity"]==old["quantity"] and
                row["unit_price"]==old["unit_price"] and
                row["printed_amount"]==old["printed_amount"] and
                abs(float(row["row_y"])-float(old["row_y"]))<=11
                for old in previous)
            if existing:continue
            proof={role:src.get(tuple(pboxes[role])) for role in v6_used}
            identifier=hashlib.sha256((sha+"|"+pagekey+"|"+row["numeric_box_json"]).encode()).hexdigest()[:24]
            newcandidates.append(dict(source_id=suspicious[0]["source_id"],
              page=suspicious[0]["source_pdf_page"],source_sha256=sha,
              evidence_key=identifier,
              proposed_quantity=row["quantity"],proposed_unit_price=row["unit_price"],
              proposed_amount=row["printed_amount"],
              candidate_primary_rate_amount_product=row["computed_amount"],
              same_row_numeric_boxes=row["numeric_box_json"],
              newly_source_image_independently_detected_fields=";".join(v6_used),
              new_v6_original_crop_proofs_json=json.dumps(proof,ensure_ascii=False),
              table_column_headers_from_combined_text=row["header_json"],
              machine_original_price_rows=0,
              human_expert_visual_confirmed=False,
              full_source_printed_price_line_count_unknown=True,
              source_stage="V6_NEW_BOX_AND_V5_COLUMN_ARITHMETIC_MACHINE_ONLY"))
            added_on_this_page+=1
        if added_on_this_page:
            pages[suspicious[0]["source_id"]]+=1
            reasons["NEW_MIXED_GEOMETRY_POSSIBLE_PRICE_ROW"]+=added_on_this_page
        else:
            reasons["SUPPLEMENTARY_TOKENS_NO_NEW_SAFE_ROW_BINDING"]+=1
    if newcandidates and len({x["evidence_key"] for x in newcandidates})!=len(newcandidates):
        raise ValueError("Duplicated new v6 mixed row identities")
    csv_write(OUT/"v14-independent-v6-detected-new-priced-row-hypotheses.csv",newcandidates)
    summary=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),
        independent_full_source_JPEG_page_detection_completed=1501,
        independent_new_text_regions_readback=len(items),
        new_PPOCR_v6_recognized_high_confidence_table_or_numeric_tokens_injected=total_tokens,
        machine_only_new_table_price_row_hypotheses=len(newcandidates),
        source_PDFs_with_new_hypotheses=len(pages),
        caution_original_printed_source_line_truth_unknown=True,
        not_independent_text_verification_of_all_columns_or_names=True,
        formal_price_DB_writes=0,machine_and_V9_unchanged=True,
        stage_counts=dict(reasons))
    (OUT/"v14-independent-source-detector-mixed-row-summary.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

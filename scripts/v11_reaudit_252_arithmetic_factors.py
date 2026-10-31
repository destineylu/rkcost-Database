"""V11 forensic arithmetic review of all 252 mismatches: stage/frequency
multipliers, displayed-rate rounding, composite additional fee, or OCR binding.

Only creates isolated evidence. A plausible arithmetic formula cannot
overwrite an explicitly printed original amount or approve any price.
"""
from __future__ import annotations
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter
from contextlib import closing
from decimal import Decimal
import csv,sqlite3,json,re
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
CSV=QA/"ALL-252-amount-difference-source-evidence.csv"
DB=BASE/"machine-drafts.sqlite3"
def dec(x):
    try:return Decimal(str(x or "").replace(",","").replace("，","").replace("¥","").replace("￥","").strip())
    except Exception:return None
def cv(t):return str(t or "").replace(",","").strip()
def savecsv(p,records):
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]),extrasaction="ignore")
        w.writeheader();w.writerows(records)
    tmp.replace(p)
def run():
    with CSV.open(encoding="utf-8-sig",newline="") as f:
        entries=list(csv.DictReader(f))
    if len(entries)!=252:raise ValueError("Frozen amount QC cohort changed")
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        rows={x[0]:(x[1],x[2],x[3],x[4],x[5]) for x in db.execute("""
        SELECT r.draft_id,r.evidence_json,c.ocr_json,c.image_path,
               r.source_id,r.page_number
        FROM machine_row_drafts r
        JOIN machine_page_checkpoint c ON c.page_key=r.page_key
        WHERE r.arithmetic_status='MISMATCH'
        """)}
    # Some strict machine arithmetic mismatches may not carry MISMATCH when
    # original model marked DIFFERENT/NOT_EVALUATED; handle by explicit lookup.
    if len([x for x in entries if x["draft_id"] not in rows])>0:
        with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
            for x in entries:
                if x["draft_id"] in rows:continue
                row=db.execute("""select r.evidence_json,c.ocr_json,c.image_path,
                                 r.source_id,r.page_number
                       from machine_row_drafts r JOIN machine_page_checkpoint c
                       ON c.page_key=r.page_key where r.draft_id=?""",
                       (x["draft_id"],)).fetchone()
                if not row:raise ValueError("Missing original machine draft")
                rows[x["draft_id"]]=tuple(row)
    out=[];c=Counter()
    ocr_cache={}
    for x in entries:
        ej,ocr_path,img_path,sid,page=rows[x["draft_id"]]
        evidence=json.loads(ej)
        a,b,printed=(dec(x[k]) for k in ("quantity","machine_unit_rate","machine_amount"))
        if None in (a,b,printed):raise ValueError("Strict arithmetic fields should be numeric")
        product=a*b;abs_diff=abs(printed-product)
        tolerance=abs(a)*Decimal(".005")+Decimal(".01")
        factor=""
        if product!=0:
            ratio=printed/product
            nearest=ratio.to_integral_value()
            if nearest in tuple(map(Decimal,range(2,13))) and abs(ratio-nearest)<Decimal(".001"):
                factor=str(nearest)
        interval="";strong_factor=False;factor_stated=False;possible_fee=""
        if factor:
            cells=evidence.get("cells") or []
            frequency=evidence.get("annual_frequency")
            # Explicit original price table frequency cell or layout context.
            candidates=[str(v).strip() for v in cells]
            if str(frequency or "").strip()==factor:
                strong_factor=True;interval="ORIGINAL_MACHINE_SOURCE_FREQUENCY_FIELD"
            elif factor in candidates:
                factor_stated=True;interval="MACHINE_SOURCE_ROW_HAS_FACTOR_LITERAL"
        if ocr_path and Path(ocr_path).is_file():
            if ocr_path not in ocr_cache:
                d=json.loads(Path(ocr_path).read_text("utf8"))
                ocr_cache[ocr_path]=list(zip(d.get("rec_texts",[]),d.get("rec_boxes",[])))
            toks=ocr_cache[ocr_path]
            box=evidence.get("row_bbox") or []
            if len(box)==4:
                within=[(str(t),bbox) for t,bbox in toks if isinstance(bbox,list) and len(bbox)>=4
                        and float(bbox[1])>=float(box[1])-18 and float(bbox[3])<=float(box[3])+18
                        and float(bbox[0])>=float(box[0])-18 and float(bbox[2])<=float(box[2])+45]
                if factor:
                    # Multipliers in a separate aligned OCR numeric cell
                    # support a frequency hypothesis, not a business rule.
                    numbers=[t for t,coords in within if cv(t)==factor]
                    if numbers:
                        factor_stated=True
                        if not interval:interval="OCR_ROW_WITH_FACTOR_LITERAL"
                if abs_diff>0 and a==1 and b>0 and printed>b:
                    fee=printed-b
                    for t,coords in within:
                        if dec(t)==fee:
                            possible_fee=str(fee)
                            break
        if abs_diff<=tolerance:
            label="P2_RATE_ROUNDING_COMPATIBLE"
        elif strong_factor:
            label="P1_EXPLICIT_SOURCE_FREQUENCY_FACTOR"
        elif factor and factor_stated:
            label="P1_ROW_FACTOR_PRESENT_NEEDS_ORIENTATION"
        elif factor:
            label="P1_MULTIPLIER_RATIO_SUGGESTED_NOT_PROVEN"
        elif possible_fee:
            label="P1_ADDITIONAL_PRICE_COMPONENT_SAME_SOURCE_OCR_ROW"
        elif x["review_priority"]=="P0_SOURCE_AMOUNT_NOT_INDEPENDENTLY_BOUND":
            label="P0_MISSING_ROW_BOUND_PRINTED_AMOUNT_EVIDENCE"
        else:
            label="P1_OTHER_AMOUNT_BINDING_OR_PRICE_STAGE"
        c[label]+=1
        out.append(dict(**x,
              V11_arithmetic_cause_triage=label,
              V11_row_factor_ratio=factor,
              V11_source_frequency_proof=interval,
              V11_potential_extra_cost_OCR_row=possible_fee,
              V11_derived_amount_is_never_authoritative=True,
              V11_this_process_writes_no_prices=True,
              V11_original_pdf_source_human_verified=False))
    savecsv(QA/"V11-252-AMOUNT-FACTOR-AND-ROUNDING-TRIAGE.csv",out)
    report=dict(utc=datetime.now(timezone.utc).isoformat(),all_252_source_mismatch_cases=len(out),
                reason_counts=dict(c),
                unresolved_requires_per_row_original_visual_verification=True,
                published_price_changes=0,original_OCR_database_unchanged=True)
    (QA/"V11-252-AMOUNT-FACTOR-AND-ROUNDING-SUMMARY.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

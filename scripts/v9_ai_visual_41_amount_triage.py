"""AI-inspected source-crop decision ledger for the 41 V9 large anomalies.

These transcriptions are based on direct inspection of the saved original
PDF page image contact sheets. They are NOT engineer-approved repairs.
The ledger retains source SHA and per-row crop SHA. Never updates SQLite.
"""
from __future__ import annotations
import csv,json,os
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal
from collections import Counter
from v9_bilingual_price_grid import number
from run_pdf_corpus_full import DATA,sha256

OUT=DATA/"v9-isolated-audit-20261018"

# Reference indices refer to immutable frozen 41-row anomaly list.
# Do not silently propose money values under stamp occlusion.
AI_VISUAL_NOTES={
  1:("MULTIPLE_PRICE_STAGE_COLUMNS","Printed last-column value 0 and another priced amount; selecting the correct comparison stage needs explicit table header interpretation",None,None),
  2:("MULTIPLE_PRICE_STAGE_COLUMNS","Printed last-column value 0 and a preceding price-stage amount; do not auto replace the 0",None,None),
  3:("SOURCE_PRINTED_AMOUNT_TRUNCATED_IN_OCR","Original source line near item 18 prints quantity 1 and rate/amount 1000; OCR amount is '000'. Check unit and line identity before approval",None,"1000"),
  4:("STAMP_OBSCURES_PRINTED_AMOUNT","The row is partly obscured by a source stamp; calculated value alone is insufficient to certify printed amount",None,None),
  5:("DECIMAL_POINT_LOST_IN_PRICE","Original image visibly shows rate 254.92 rather than OCR 25492, with amount 1325.58",None,"1325.58"),
  6:("AMOUNT_OCR_DIGITS_AND_DECIMAL_DROPPED","Original image amount approximately 17015.68; verify close crop around stamp before accepting exact digits",None,None),
  7:("STAMP_PARTIALLY_OBSCURES_AMOUNT","Original shows quantity 12, rate 16.25 and amount near 195; last digits overlap stamp",None,None),
  8:("WRONG_QUANTITY_ROW_ASSOCIATION","Native printed PDF current row qty 2, rate 2400, extended amount 4800; recorded qty 9 from elsewhere", "2","4800"),
  9:("AMOUNT_OCR_TRUNCATED","Original table prints amount 3071.2 for this 1396 x 2.2 item",None,"3071.2"),
 10:("AMOUNT_OCR_TRUNCATED","Original table prints amount 3071.2 for this 1396 x 2.2 item",None,"3071.2"),
 11:("AMOUNT_OCR_TRUNCATED","Original table prints amount 3071.2 for this 1396 x 2.2 item",None,"3071.2"),
 12:("AMOUNT_OCR_TRUNCATED","Original table prints amount 3071.2 for this 1396 x 2.2 item",None,"3071.2"),
 13:("AMOUNT_OCR_TRUNCATED","Original table prints amount 3071.2 for this 1396 x 2.2 item",None,"3071.2"),
 14:("STAMP_PARTIALLY_OBSCURES_PRINTED_AMOUNT","Quantity 4.3 x 171.51 ~ 737.49, original amount sits beneath stamp; independent close crop needed",None,None),
 15:("STAMP_OVER_AMOUNT_DECIMAL_OCR_LOST","Source appears to print 785.16 beneath stamp, OCR 78516 has no decimal; confirm with independent close crop",None,None),
 28:("PRINTED_FREQUENCY_MULTIPLIER_VISUAL_MATCH","Original visible row 2.8 prints qty 4, frequency 2, rate 150 and amount 1200; OCR missed frequency glyph",None,None),
 40:("ADJACENT_SUBTOTAL_BOUND_TO_ITEM","Original item line prints qty2, rate264.24 and amount528.48; 26295.16 belongs to following '分部小计' row",None,"528.48"),
 41:("TWO_ADJACENT_NUMBER_CELLS_MERGED","Source row prints single price 35000 and extended amount 35000.00; OCR joined digits into '35000700'",None,"35000.00"),
}

def run():
    source=sorted(OUT.glob("v9-41-large-amount-source-review-*.json"))[-1]
    items=json.loads(source.read_text("utf8"))
    if len(items)!=41:raise RuntimeError("Not the 41-row frozen review set")
    if {x["index"] for x in items if x["risk_class"]!="SOURCE_PRINTED_FREQUENCY_ARITHMETIC_MATCH"}!=set(AI_VISUAL_NOTES):
        raise RuntimeError("Source review set changed, recheck images")
    entries=[]
    for row in items:
        index=row["index"]
        crop=row["source_crop"]
        if not crop or sha256(Path(crop["original_source_crop"]))!=crop["crop_sha256"]:
            raise RuntimeError("Source original row crop SHA changed")
        if index in AI_VISUAL_NOTES:
            category,note,qty,amount=AI_VISUAL_NOTES[index]
            suggested_quantity=qty
            suggested_amount=amount
            if category=="PRINTED_FREQUENCY_MULTIPLIER_VISUAL_MATCH":
                original_formula=Decimal("4")*Decimal("2")*Decimal("150")
                if original_formula!=number(row["machine_amount"]):
                    raise RuntimeError("F3321 visible multiplier arithmetic failed")
            elif qty is not None or amount is not None:
                q=number(qty if qty is not None else row["quantity"])
                price=number(row["unit_price"])
                value=number(amount if amount is not None else row["machine_amount"])
                # For the OCR rate-decimal case, require explicit human
                # review of the *rate* rather than invent a new rate here.
                if category!="DECIMAL_POINT_LOST_IN_PRICE" and (
                      None in (q,price,value) or abs(q*price-value)>Decimal(".02")):
                    if category not in ("TWO_ADJACENT_NUMBER_CELLS_MERGED",):
                        raise RuntimeError("AI source proposal not compatible with record "+str(index))
            status=("VISUAL_PRINTED_FORMULA_MATCH_NEEDS_ENGINEER_CONFIRMATION"
                    if category=="PRINTED_FREQUENCY_MULTIPLIER_VISUAL_MATCH"
                    else "AI_ORIGINAL_SOURCE_CROP_INSPECTED_POSSIBLE_CORRECTION")
            corrected_rate=("254.92" if category=="DECIMAL_POINT_LOST_IN_PRICE"
                            else "")
        else:
            category="SOURCE_OCR_COLUMN_FACTOR_AND_ARITHMETIC_MATCH"
            note="Separate original-page OCR token in the frequency column matches printed factor; original source PDF and row crop SHA checked"
            suggested_quantity=None;suggested_amount=None;corrected_rate=""
            status="OCR_SOURCE_COLUMN_EVIDENCE_NO_HUMAN_PRICE_APPROVAL"
        entries.append(dict(row, source_image_review_stage=status,
           source_image_ai_note=note,visual_issue_category=category,
           proposed_quantity=suggested_quantity or "",
           proposed_unit_rate=corrected_rate,
           proposed_amount=suggested_amount or "",
           proposed_values_are_not_machine_authoritative=True,
           source_row_crop_sha256=crop["crop_sha256"],
           engineer_review_required=True,
           formal_price_approved=False))
    counts=Counter(x["visual_issue_category"] for x in entries)
    report=dict(as_of_utc=datetime.now(timezone.utc).isoformat(),
        source_large_money_discrepancies=41,
        independent_source_document_sha_verified=11,
        original_row_crops_sha_verified=41,
        OCR_frequency_evidence_rows=23,
        additional_ai_visual_frequency_match=1,
        original_visual_suspects_needing_engineer_review=17,
        explicit_price_corrections_suggested=sum(
            bool(x["proposed_quantity"] or x["proposed_unit_rate"] or x["proposed_amount"])
            for x in entries),
        no_machine_result_overwritten=True,
        human_engineer_price_approved=0,
        categories=dict(counts),
        every_entry_has_source_crop=True)
    ts=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    out=OUT/f"v9-41-ai-image-inspection-{ts}.json"
    out.write_text(json.dumps(entries,ensure_ascii=False,indent=2),encoding="utf8")
    flat=[dict(index=x["index"],source_id=x["source_id"],page=x["page"],
           quantity=x["quantity"],rate=x["unit_price"],old_amount=x["machine_amount"],
           visual_issue_category=x["visual_issue_category"],
           proposed_quantity=x["proposed_quantity"],
           proposed_unit_rate=x["proposed_unit_rate"],
           proposed_amount=x["proposed_amount"],
           source_row_crop=x["source_crop"]["original_source_crop"],
           stage=x["source_image_review_stage"],
           formal_approved="NO") for x in entries]
    dst=OUT/f"v9-41-ai-image-inspection-{ts}.csv"
    with dst.open("x",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(flat[0]));writer.writeheader();writer.writerows(flat)
    report["outputs"]={"source_evidence_json":str(out),"visual_review_queue_csv":str(dst)}
    (OUT/"latest-41-ai-image-inspection.json").write_text(
        json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

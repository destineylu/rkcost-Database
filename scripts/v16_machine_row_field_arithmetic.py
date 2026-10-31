"""V16 9976 complete deterministic machine-row checks, isolated source audit.

Evaluates parsed OCR draft fields against Decimal mathematics and stored
machine arithmetic status, distinguishing recognized frequency multipliers.
It does NOT infer the printed price, does NOT accept business price terms,
and cannot turn a machine row into HUMAN_CONFIRMED.
"""
from __future__ import annotations
import sqlite3,decimal,csv,json
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone
from contextlib import closing
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.v16_corpus_acceptance import MACHINE,OUT,utc

OUT_CSV=OUT/"V16-9976-MACHINE-DRAFT-NUMERIC-FIELD-AUDIT.csv"
SUMMARY=OUT/"V16-9976-MACHINE-DRAFT-ARITHMETIC-SUMMARY.json"
def num(v):
    t=str(v or "").strip().replace("，","").replace(",","").replace("¥","").replace("￥","")
    if not t:return None
    try:
        n=decimal.Decimal(t)
        return n if n.is_finite() else None
    except decimal.InvalidOperation:return None
def run():
    output=[];counts=Counter()
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        original=db.execute("""SELECT draft_id,page_key,source_sha256,source_id,page_number,row_index,
              item_name,project_feature,unit,quantity,unit_price,amount,
              arithmetic_status,draft_status,review_status,evidence_json
              FROM machine_row_drafts ORDER BY source_id,page_number,row_index""").fetchall()
    if len(original)!=9976:raise ValueError("Original row source drifted")
    for row in original:
        (rid,key,sha,sid,page,index,name,feature,unit,q,rate,amount,astat,dstat,rstat,evidence)=row
        values=[num(x) for x in (q,rate,amount)]
        missing=[x for x,v in (("project_name",name),("unit",unit),
                    ("quantity",q),("unit_price",rate),("amount",amount))
                 if not str(v or "").strip()]
        if any(v is None for v in values):
            arithmetic="UNPARSABLE_OR_MISSING_SOURCE_NUMERIC_FIELDS"
            delta=""
        else:
            quantity,unitprice,printed=values
            d=printed-quantity*unitprice
            delta=str(d)
            tolerance=max(decimal.Decimal(".015"),
                          abs(quantity)*decimal.Decimal(".005")+decimal.Decimal(".01"))
            if astat=="PASS_WITH_FREQUENCY":
                arithmetic="MACHINE_FREQUENCY_PRICE_COMPONENT_REQUIRES_PRINTED_MULTIPLIER_SCOPE"
            elif abs(d)<=tolerance:
                arithmetic="MACHINE_DECIMAL_QUANTITY_RATE_AMOUNT_SELF_CONSISTENT"
            else:
                arithmetic="MACHINE_QUANTITY_RATE_AMOUNT_DIFFER_FROM_PRINTED_MACHINE_AMOUNT"
        if missing:
            risk="MACHINE_SOURCE_FIELDS_INCOMPLETE"
        elif arithmetic=="MACHINE_DECIMAL_QUANTITY_RATE_AMOUNT_SELF_CONSISTENT":
            risk="MACHINE_FORMULA_SELF_CONSISTENT_NOT_SOURCE_APPROVED"
        else:
            risk="MACHINE_NUMERIC_OR_PRICING_MULTIPLIER_NEEDS_SOURCE_REVIEW"
        counts[risk]+=1;counts["original_status:"+str(astat)]+=1
        output.append(dict(source_id=sid,source_sha=sha,page=page,
            original_draft_id=rid,source_page_key=key,source_row_index=index,
            machine_name=name,original_machine_feature=feature,unit=unit,
            quantity=q,unit_price=rate,amount=amount,
            original_arithmetic_status=astat,independent_decimal_delta=delta,
            independent_decimal_check=arithmetic,
            missing_basic_fields=";".join(missing),machine_risk=risk,
            original_pdf_visual_source_row_verified=False,
            source_name_unit_full_text_verified=False,
            tax_basis_and_contract_price_stage_verified=False,
            professional_HUMAN_CONFIRMED=False,
            formal_price_publication_allowed=False))
    temp=OUT_CSV.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(output[0]))
        writer.writeheader();writer.writerows(output)
    temp.replace(OUT_CSV)
    data=dict(utc=utc(),original_machine_drafts_checked=len(output),
        machine_field_arithmetic_class_counts=dict(counts),
        source_original_accepted_prices=0,
        complete_source_row_recall_not_established=True,
        number_of_machine_drafts_does_not_equal_priced_source_line_count=True,
        original_ocr_and_formal_price_registry_unmodified=True)
    SUMMARY.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(data,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

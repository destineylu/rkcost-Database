"""V9 isolated recovery: tightly header-bound English/Chinese construction BOQs.

Recover only pages with a unique aligned Item / Description / Qty / Unit /
Unit Price / Amt RMB English header, independent OCR box evidence for every
number, and original printed quantity*unit_price == amount.

Never guess a rate from multiplication. Never alter the frozen parser or
live machine database. Each candidate is REVIEW_REQUIRED until engineer audit.
"""
from __future__ import annotations
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
from statistics import median

VERSION="V9_BILINGUAL_PRICE_GRID_ISOLATED_01"
SERIAL=re.compile(r"^\d{1,2}\.\d{1,3}$")
# This specialization covers transparent, printed English units only.
UNITS={"sm","sqm","sq.m","m2","m²","nos","no","sum","lm","m","job",
       "times","points","set","sets","ea","pc","pcs","kg","lot","unit"}
NUMBER=re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?$")
AMT_HEADING=re.compile(r"^amt\.?\s*(?:rmb)?$",re.I)

def number(text):
    s=str(text).strip()
    if not NUMBER.fullmatch(s):return None
    try:return Decimal(s.replace(",",""))
    except InvalidOperation:return None

def tokens_from_ocr(ocr):
    result=[]
    texts=ocr.get("rec_texts") or []
    boxes=ocr.get("rec_boxes") or []
    scores=ocr.get("rec_scores") or []
    for i,(text,box) in enumerate(zip(texts,boxes)):
        if not isinstance(box,(list,tuple)) or len(box)<4:continue
        x0,y0,x1,y1=map(float,box[:4])
        if x1<=x0 or y1<=y0:continue
        text=str(text).strip()
        if not text:continue
        result.append(dict(i=i,text=text,x0=x0,y0=y0,x1=x1,y1=y1,
                           cx=(x0+x1)/2,cy=(y0+y1)/2,
                           score=(float(scores[i]) if i<len(scores) else None)))
    return result

def parse(ocr,*,source_sha256=None,source_id=None,page_number=None):
    tokens=tokens_from_ocr(ocr)
    heads={
      "item":lambda t:t.lower()=="item",
      "description":lambda t:t.lower()=="description",
      "quantity":lambda t:t.lower() in ("qty","quantity"),
      "unit":lambda t:t.lower()=="unit",
      "rate":lambda t:t.lower()=="unit price",
      "amount":lambda t:bool(AMT_HEADING.fullmatch(t)),
    }
    hdrs={}
    for role,check in heads.items():
        found=[t for t in tokens if check(t["text"])]
        if len(found)!=1:
            return [],dict(version=VERSION,reason="MISSING_OR_MULTIPLE_ENGLISH_HEADERS",
                           role=role,occurrences=len(found))
        hdrs[role]=found[0]
    h=hdrs
    hcy=[t["cy"] for t in h.values()]
    if max(hcy)-min(hcy)>34 or not (
        h["item"]["cx"]<h["description"]["cx"]<h["quantity"]["cx"]<
        h["unit"]["cx"]<h["rate"]["cx"]<h["amount"]["cx"]):
        return [],dict(version=VERSION,reason="HEADER_GEOMETRY_NOT_UNIQUE")
    if h["quantity"]["cx"]-h["description"]["cx"]<100:
        return [],dict(version=VERSION,reason="DESCRIPTION_QUANTITY_TOO_CLOSE")
    header_bottom=max(t["y1"] for t in h.values())
    rows=[t for t in tokens if SERIAL.fullmatch(t["text"]) and
          abs(t["cx"]-h["item"]["cx"])<=40 and
          t["cy"]>header_bottom+12]
    rows.sort(key=lambda t:t["cy"])
    if not rows:return [],dict(version=VERSION,reason="NO_PRINTED_ORDINALS")
    if len({r["text"] for r in rows})!=len(rows):
        return [],dict(version=VERSION,reason="NONUNIQUE_PRINTED_ORDINALS")
    # Distinguish the right-aligned rate and amount values using the printed
    # column heads. No math-based field selection is ever allowed.
    sep=h["amount"]["x0"]-85
    if not (h["rate"]["x1"]+14 < sep < h["amount"]["cx"]):
        return [],dict(version=VERSION,reason="RATE_AMOUNT_BOUNDARY_AMBIGUOUS")
    out=[]
    audit=[]
    for j,serial in enumerate(rows):
        cy=serial["cy"]
        # Text baselines sometimes drift by 5-12 pixels in a scanned grid.
        near=[t for t in tokens if abs(t["cy"]-cy)<=20 and
              t["cy"]>header_bottom+10 and t["i"]!=serial["i"]]
        def select(col,check):
            matches=[t for t in near if col(t) and check(t["text"])]
            return matches[0] if len(matches)==1 else None
        qty=select(lambda t: h["quantity"]["x0"]-20<=t["cx"]<=h["quantity"]["x1"]+18,
                   lambda s:number(s) is not None)
        unit=select(lambda t:h["unit"]["x0"]-18<=t["cx"]<=h["unit"]["x1"]+19,
                    lambda s:s.strip().lower() in UNITS)
        rate=select(lambda t: h["unit"]["x1"]+5<=t["x0"] and t["x1"]<sep-12,
                    lambda s:number(s) is not None)
        amount=select(lambda t: t["x0"]>h["rate"]["x1"]+4 and t["x1"]>sep+10
                      and t["x1"]<=h["amount"]["x1"]+17,
                    lambda s:number(s) is not None)
        description=[t for t in near if
                     h["description"]["x0"]-10<=t["x0"]<h["quantity"]["x0"]-32
                     and t["x1"]<h["quantity"]["x0"]-25
                     and len(t["text"])>=7
                     and not SERIAL.fullmatch(t["text"])]
        description=sorted(description,key=lambda t:(abs(t["cy"]-cy),t["x0"]))
        name=(description[0] if description else None)
        if None in (qty,unit,rate,amount,name):
            audit.append(dict(ordinal=serial["text"],decision="REVIEW_INCOMPLETE_PRINTED_FIELDS",
                              observed={key:val["text"] if val else None for key,val in
                                        dict(quantity=qty,unit=unit,unit_price=rate,
                                             amount=amount,item_name=name).items()}))
            continue
        q,p,a=number(qty["text"]),number(rate["text"]),number(amount["text"])
        if q is None or p is None or a is None or abs(q*p-a)>Decimal(".01"):
            audit.append(dict(ordinal=serial["text"],decision="REVIEW_ARITHMETIC_OR_NUMERIC_MISMATCH",
                              quantity=qty["text"],unit_price=rate["text"],
                              amount=amount["text"],
                              arithmetic_delta=(str(a-q*p) if None not in (q,p,a) else None)))
            continue
        fields={"item_name":name,"quantity":qty,"unit":unit,
                "unit_price":rate,"amount":amount}
        bound=dict(version=VERSION,source_sha256=source_sha256,
             source_id=source_id,page_number=page_number,
             printed_ordinal=serial["text"],
             item_name=name["text"],project_feature=None,
             quantity=qty["text"],unit=unit["text"],
             unit_price=rate["text"],amount=amount["text"],
             arithmetic_status="PASS",approval_status="AI_CANDIDATE_REVIEW_REQUIRED",
             source_evidence=dict(header_indices={k:v["i"] for k,v in h.items()},
                 header_text={k:v["text"] for k,v in h.items()},
                 printed_item_index=serial["i"],
                 fields={k:{"ocr_text":v["text"],"ocr_index":v["i"],
                            "ocr_box":[v["x0"],v["y0"],v["x1"],v["y1"]],
                            "confidence":v["score"]} for k,v in fields.items()}))
        out.append(bound)
        audit.append(dict(ordinal=serial["text"],decision="PROPOSE_ROW_UNAPPROVED",
                          arithmetic_delta="0.00" if q*p==a else str(a-q*p)))
    return out,dict(version=VERSION,reason="HEADER_MATCHED_STRICT",
                    printed_ordinals=len(rows),candidate_rows=len(out),
                    review_rows=len(rows)-len(out),ordinal_audit=audit)

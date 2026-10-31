"""V9 dedicated, fail-closed recovery for three original-source reviewed BOQs.

These three styles are deliberately isolated: changing F0919 layout must not
impact the F0077 frozen V9 regression. All money cells are read directly
from independent OCR tokens and numerically compared to original printed
extended amounts. No OCR refiring, guessed rates or business approvals.
"""
from __future__ import annotations
import re
from decimal import Decimal
from statistics import median
from v9_bilingual_price_grid import tokens_from_ocr,number

VERSION="V9_THREE_SOURCE_STYLE_01"

def _one(items, predicate, *, near=None):
    matches=[t for t in items if predicate(t) and (near is None or
                                            abs(t["cy"]-near)<=19)]
    return matches[0] if len(matches)==1 else None

def _money(s):
    return number(s)

def _bound(sid,page,serial,name,q,unit,rate,amount,headers=None,
           unit_review=False,description_review=False,extra=None):
    fields=dict(item_name=name,quantity=q,unit=unit,
                unit_price=rate,amount=amount)
    if any(x is None for x in (serial,name,q,rate,amount)):
        raise RuntimeError("Incomplete priced row")
    qs=q["text"]
    qtydigits=re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([^\d\s]+)\s*",qs)
    actual_quantity=qtydigits.group(1) if qtydigits else qs
    actual_unit=(qtydigits.group(2) if qtydigits else unit["text"] if unit else None)
    dq,dr,da=_money(actual_quantity),_money(rate["text"]),_money(amount["text"])
    if None in (dq,dr,da) or abs(dq*dr-da)>Decimal("0.01"):
        raise RuntimeError("Unbalanced OCR line")
    return dict(version=VERSION,source_id=sid,page_number=page,
        printed_ordinal=serial["text"],item_name=name["text"],
        quantity=actual_quantity,unit=actual_unit,
        unit_price=rate["text"],amount=amount["text"],
        arithmetic_status="PASS",approval_status="AI_CANDIDATE_REVIEW_REQUIRED",
        item_name_visual_review_required=description_review,
        unit_visual_review_required=unit_review,
        source_evidence=dict(headers={k:v["i"] for k,v in (headers or {}).items()},
            printed_item_index=serial["i"],
            fields={k:dict(ocr_index=v["i"],text=v["text"],
                           bbox=[v["x0"],v["y0"],v["x1"],v["y1"]],
                           confidence=v["score"])
                    for k,v in fields.items() if v is not None},
            extra=extra or {}))

def furniture_f0919(ocr):
    t=tokens_from_ocr(ocr)
    spec={"item":lambda x:x.lower()=="ltem",
          "description":lambda x:x.lower()=="description",
          "quantity":lambda x:x.lower()=="qty",
          "unit":lambda x:x.lower()=="unit",
          "price":lambda x:x.lower()=="unit price",
          "amount":lambda x:x.replace(" ","").lower()=="amt.rmb"}
    h={k:_one(t,lambda q:f(q["text"])) for k,f in spec.items()}
    if any(v is None for v in h.values()):
        return [],{"reason":"F0919_HEADER_ABSENT_OR_AMBIGUOUS"}
    if max(v["cy"] for v in h.values())-min(v["cy"] for v in h.values())>25:
        return [],{"reason":"F0919_HEADER_ALIGNMENT_FAIL"}
    if not (h["item"]["cx"]<h["description"]["cx"]<h["quantity"]["cx"]<
            h["unit"]["cx"]<h["price"]["cx"]<h["amount"]["cx"]):
        return [],{"reason":"F0919_HEADER_ORDER_INVALID"}
    subtotals=[p["cy"] for p in t if "Sub-Total of Section A" in p["text"]]
    if len(subtotals)!=1:return [],{"reason":"F0919_SECTION_SUBTOTAL_AMBIGUOUS"}
    end=subtotals[0]
    serials=sorted([p for p in t if re.fullmatch(r"1\.[1-6]",p["text"]) and
                    abs(p["cx"]-h["item"]["cx"])<35 and
                    h["item"]["cy"]+65<p["cy"]<end],key=lambda x:x["cy"])
    if len(serials)!=6 or len({x["text"] for x in serials})!=6:
        return [],{"reason":"F0919_PRINTED_ORDINALS_NOT_EXACTLY_SIX"}
    rows=[]
    for item in serials:
        cy=item["cy"]
        matches=lambda predicate:_one(t,predicate,near=cy)
        name=matches(lambda v:h["description"]["x0"]-15<=v["x0"] and
                     v["x1"]<h["quantity"]["x0"]-60 and len(v["text"])>=9)
        qty=matches(lambda v:h["quantity"]["x0"]-17<=v["cx"]<=h["quantity"]["x1"]+14
                    and number(v["text"]) is not None)
        unit=matches(lambda v:h["unit"]["x0"]-20<=v["cx"]<=h["unit"]["x1"]+17
                    and v["text"].lower() in {"lm","nos","sum"})
        rate=matches(lambda v:h["price"]["x0"]-30<=v["x0"] and
                     v["x1"]<=h["price"]["x1"]+6 and number(v["text"]) is not None)
        amount=matches(lambda v:v["x0"]>=h["price"]["x1"]+25 and
                       v["x1"]<h["amount"]["x0"]-40 and number(v["text"]) is not None)
        if any(q is None for q in (name,qty,unit,rate,amount)):
            return [],{"reason":"F0919_MISSING_OR_AMBIGUOUS_CELL","ordinal":item["text"]}
        try:
            rows.append(_bound("F0919",1,item,name,qty,unit,rate,amount,h))
        except RuntimeError:
            return [],{"reason":"F0919_ARITHMETIC_NOT_PRINTED_MATCH",
                       "ordinal":item["text"]}
    return rows,{"reason":"F0919_6_ROWS_STRICT","rows":len(rows)}

def scanned_f2891(ocr):
    t=tokens_from_ocr(ocr)
    h=[x for x in t if (x["cy"]<350 and x["cy"]>250 and x["x0"]<875)]
    # The scanned Chinese header is OCR-noisy. Require its distinct physical
    # printed seven-column structure instead of guessing its mojibake text.
    if not (len(h)>=8 and any(88<=x["cx"]<=155 for x in h)
            and any(478<=x["cx"]<=550 for x in h)
            and any(620<=x["cx"]<=715 for x in h)
            and any(715<=x["cx"]<=835 for x in h)):
        return [],{"reason":"F2891_HEADER_GEOMETRY_UNRECOGNIZED"}
    serials=sorted([x for x in t if re.fullmatch(r"(?:[1-9]|1[0-4])",x["text"])
                  and 100<=x["cx"]<=147 and 320<=x["cy"]<=1030],
                  key=lambda x:int(x["text"]))
    if [int(x["text"]) for x in serials]!=list(range(1,15)):
        return [],{"reason":"F2891_NONUNIQUE_OR_MISSING_ORDINALS",
                   "found":[x["text"] for x in serials]}
    rows=[]
    for item in serials:
        cy=item["cy"]
        match=lambda predicate:_one(t,predicate,near=cy)
        qty=match(lambda x:480<=x["cx"]<=545 and number(x["text"]) is not None)
        rate=match(lambda x:632<=x["cx"]<=699 and number(x["text"]) is not None)
        amount=match(lambda x:727<=x["cx"]<=826 and number(x["text"]) is not None)
        unit=match(lambda x:556<=x["cx"]<=615 and len(x["text"])<7)
        names=[x for x in t if 157<=x["x0"]<=301 and x["x1"]<312
                  and len(x["text"])>=2 and abs(x["cy"]-cy)<=23]
        names.sort(key=lambda x:(abs(x["cy"]-cy),x["x0"]))
        name=names[0] if names else None
        if any(x is None for x in (qty,rate,amount,name)):
            return [],{"reason":"F2891_INCOMPLETE_PRINTED_COLUMNS",
                   "ordinal":item["text"]}
        try:
            rows.append(_bound("F2891",1,item,name,qty,unit,rate,amount,
                unit_review=True,description_review=True,
                extra={"source_is_raster_only":True,
                       "scanned_units_and_names_require_visual_review":True}))
        except RuntimeError:
            return [],{"reason":"F2891_PRINTED_ARITHMETIC_MISMATCH",
                       "ordinal":item["text"]}
    subtotal=_one(t,lambda x:x["text"]=="23467.60" and x["cy"]>1000)
    if subtotal is None:
        return [],{"reason":"F2891_SUBTOTAL_SOURCE_EVIDENCE_MISSING"}
    total=sum((number(r["amount"]) for r in rows),Decimal(0))
    if abs(total-Decimal("23467.60"))>Decimal("0.01"):
        return [],{"reason":"F2891_14_LINES_NOT_SUBTOTAL","sum":str(total)}
    return rows,{"reason":"F2891_14_ROWS_AND_PRINTED_SUBTOTAL",
                 "rows":14,"printed_subtotal":"23467.60"}

def repair_f3014(ocr):
    t=tokens_from_ocr(ocr)
    ordinals={n:_one(t,lambda x:x["text"]==str(n) and
                      110<x["cx"]<153 and 720<x["cy"]<815) for n in (1,2)}
    if any(v is None for v in ordinals.values()):
        return [],{"reason":"F3014_ORDINALS_MISSING"}
    rows=[]
    for n,serial in ordinals.items():
        cy=serial["cy"]
        match=lambda predicate:_one(t,predicate,near=cy)
        item=match(lambda x:185<x["cx"]<405 and len(x["text"])>2)
        qty=match(lambda x:440<x["cx"]<520 and
                  re.fullmatch(r"\d+(?:\.\d+)?[^\d\s]+",x["text"]) is not None)
        rate=match(lambda x:535<x["cx"]<641 and number(x["text"]) is not None)
        amount=match(lambda x:665<x["cx"]<765 and number(x["text"]) is not None)
        if any(x is None for x in (item,qty,rate,amount)):
            return [],{"reason":"F3014_PRICE_FIELD_MISSING","ordinal":n}
        try:
            rows.append(_bound("F3014",1,serial,item,qty,None,rate,amount,
                               unit_review=True,description_review=True,
                               extra={"source_is_raster_only":True}))
        except RuntimeError:
            return [],{"reason":"F3014_ARITHMETIC_MISMATCH","ordinal":n}
    if sum(number(r["amount"]) for r in rows)!=Decimal("6000.00"):
        return [],{"reason":"F3014_SUBTOTAL_MISMATCH"}
    # A printed tax line 780 plus 6000 gives 6780. Exclude tax/total rows.
    tax=_one(t,lambda x:x["text"]=="780.00" and 818<x["cy"]<875)
    total=next((x for x in t if "6780.00" in x["text"] and 865<x["cy"]<950),None)
    if not tax or not total:
        return [],{"reason":"F3014_TAX_AND_TOTAL_NOT_VERIFIED"}
    if Decimal("6000") + number(tax["text"])!=Decimal("6780.00"):
        return [],{"reason":"F3014_SOURCE_TOTAL_NOT_ADDITIVE"}
    return rows,{"reason":"F3014_2_ROWS_EXCLUDING_TAX",
                 "sub_total":"6000.00","tax":"780.00","document_total":"6780.00"}

"""Conservative OCR recovery of *printed* unit-rate-only quotation matrices.

Some construction quotations price one unit of material (e.g. flooring) with
a component breakup, but show NO project quantity. Do NOT invent a quantity,
line amount, or turn a cost component into the composite quoted rate.

Only accept an exact recognizable printed header combination, uniquely
spaced component columns, a numeric already-printed composite rate, and a
matching unit and item from the same printed row.
"""
from __future__ import annotations
import re
from pdf_field_binding import clean, number, UNIT_RE


def composite_unit_rates(ocr, *, image_path=None, image_sha256=None):
    raw=[]
    for i,(word,box) in enumerate(zip(ocr.get("rec_texts") or [],ocr.get("rec_boxes") or [])):
        s=clean(word)
        if not s or len(box)<4:continue
        x0,y0,x1,y1=map(float,box[:4])
        if x1>x0 and y1>y0:
            raw.append(dict(i=i,text=s,x=(x0+x1)/2,y=(y0+y1)/2,
                            x0=x0,x1=x1,y0=y0,y1=y1))
    def labels(*texts):
        return [a for a in raw if a["text"] in texts]
    # A very narrow, explicit representation subtype. In particular, a
    # different table with quantity/工程量 must be handled by the normal
    # qty × price parser, not by this conservative fallback.
    if any(a["text"] in ("数量","工程量","台数","计量数量","采购数量") for a in raw):
        return [],["COMPOSITE_RATE_ONLY_WITH_QUANTITY_HEADER_REJECTED"]
    names=labels("地板材质")
    units=labels("单位")
    totals=labels("合计单价")
    materials=labels("材料单价")
    labor=labels("安装单价")
    demolition=labels("单价(1)","单价(1)","单价(1)")  # NFKC removes fullwidth parentheses
    if not all(len(a)==1 for a in (names,units,totals,materials,labor)):
        return [],["COMPOSITE_RATE_ONLY_EXPLICIT_HEADER_NOT_FOUND"]
    name_col=names[0]["x"];unit_col=units[0]["x"];total_col=totals[0]["x"]
    mat_col=materials[0]["x"];labor_col=labor[0]["x"]
    if not (name_col<unit_col<mat_col<labor_col<total_col):
        return [],["COMPOSITE_RATE_ONLY_HEADER_LAYOUT_CONFLICT"]
    header_floor=max(a["y1"] for a in raw if a["text"] in
        ("地板材质","单位","合计单价","材料单价","安装单价",
         "单价(1)","单价(2)","(1+2+3+4)"))
    if header_floor > min((a["y"] for a in raw if number(a["text"]) is not None
                          and abs(a["x"]-total_col)<35),default=float("inf")):
        return [],["COMPOSITE_RATE_ONLY_DATA_ABOVE_HEADER"]
    candidates=[a for a in raw if a["y0"]>header_floor+5 and
                abs(a["x"]-total_col)<max(32,(labor_col-mat_col)*.4)
                and number(a["text"]) is not None]
    if not candidates:
        return [],["COMPOSITE_RATE_ONLY_NO_PRINTED_COMPOSITE_RATE"]
    records=[];reasons=[]
    for i,t in enumerate(sorted(candidates,key=lambda z:z["y"])):
        lo=t["y"]-34
        hi=t["y"]+38
        c=[a for a in raw if lo<=a["y"]<=hi]
        u=[a for a in c if abs(a["x"]-unit_col)<42 and UNIT_RE.fullmatch(a["text"])]
        # Printed item material may wrap onto an adjacent second line.
        item=[a for a in c if abs(a["x"]-name_col)<65 and
              any(ch.isalpha() or "\u4e00"<=ch<="\u9fff" for ch in a["text"])
              and number(a["text"]) is None]
        comps={}
        for name,x in (("material",mat_col),("installation",labor_col)):
            values=[a for a in c if abs(a["x"]-x)<39 and number(a["text"]) is not None]
            if len(values)==1:comps[name]=values[0]
        if len(u)!=1 or not item or len(comps)!=2:
            reasons.append(dict(printed_composite_rate=t["text"],
                                reason="COMPOSITE_RATE_ONLY_INCOMPLETE_EXPLICIT_CELLS"))
            continue
        # Printed composite number is independently required; do not compute
        # one from the individual components. Incomplete components remain
        # evidence, not a basis for guessing any missing columns.
        name=" ".join(a["text"] for a in sorted(item,key=lambda v:(v["y"],v["x"])))
        records.append(dict(row_index=i+1,group_index=0,item_name=name,
             project_feature=None,unit=u[0]["text"],quantity=None,
             unit_price=t["text"],amount=None,
             brand=None,arithmetic_status="NOT_EVALUATED",
             binding_status="REVIEW_REQUIRED",
             evidence={
               "method":"OCR_EXPLICIT_COMPOSITE_UNIT_RATE_WITHOUT_QUANTITY",
               "source_type":"OCR","record_type":"UNIT_RATE_ONLY",
               "unit_rate_basis":"PRINTED_COMPOSITE_TOTAL_RATE_NOT_COMPONENT",
               "printed_quantity_absent":True,
               "printed_header_indices":{
                   "item":names[0]["i"],"unit":units[0]["i"],
                   "material_rate":materials[0]["i"],
                   "installation_rate":labor[0]["i"],
                   "composite_rate":totals[0]["i"]},
               "printed_component_tokens":{
                   key:{"token":v["text"],"ocr_box_index":v["i"]}
                   for key,v in comps.items()},
               "rate_token_index":t["i"],
               "row_bbox":[min(v["x0"] for v in c),min(v["y0"] for v in c),
                           max(v["x1"] for v in c),max(v["y1"] for v in c)],
               "image_path":str(image_path) if image_path else None,
               "image_sha256":image_sha256,
               "issues":["COMPOSITE_RATE_ONLY_NO_QUANTITY_NO_AMOUNT",
                         "OCR_NEEDS_VISUAL_CELL_VALIDATION",
                         "PRICE_BASIS_COMPOSITE_COMPONENTS_REVIEW"],
               "visual_verified":False,"field_binding_verified":False}))
    return records,reasons

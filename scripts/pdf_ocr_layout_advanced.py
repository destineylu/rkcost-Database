"""Conservative OCR layout detectors for *printed* prices missed by generic headers.

These two representation-aware subtypes require exact visible printed headings,
stable separate physical columns, unique numeric boxes, and printed arithmetic.
They never calculate missing price values or promote a machine draft.
"""
from __future__ import annotations
import re
from decimal import Decimal
from pdf_field_binding import clean, number, arithmetic


def _boxes(ocr):
    scores=ocr.get("rec_scores") or []
    out=[]
    for i,(raw,box) in enumerate(zip(ocr.get("rec_texts") or [],ocr.get("rec_boxes") or [])):
        if not isinstance(box,(list,tuple)) or len(box)<4:continue
        x0,y0,x1,y1=map(float,box[:4])
        txt=clean(raw)
        if not txt or x1<=x0 or y1<=y0:continue
        out.append(dict(i=i,text=txt,x=(x0+x1)/2,y=(y0+y1)/2,
                        x0=x0,y0=y0,x1=x1,y1=y1,
                        score=float(scores[i]) if i<len(scores) else None))
    return out


def _unique(rows,x,y,*,dx=44,dy=26,numeric=False):
    matches=[t for t in rows if abs(t["x"]-x)<dx and abs(t["y"]-y)<dy and
             (number(t["text"]) is not None if numeric else number(t["text"]) is None)]
    return matches[0] if len(matches)==1 else None


def _evidence(kind,header,items,unit_basis, *, extra=None):
    tokens=sorted({t["i"]:t for t in items}.values(),key=lambda t:t["i"])
    data=dict(method="OCR_EXPLICIT_LAYOUT_V2",source_type="OCR",
       record_type=kind,header_source_indices=[x["i"] for x in header],
       row_tokens=[dict(ocr_box_index=t["i"],text=t["text"],
                         bbox=[t["x0"],t["y0"],t["x1"],t["y1"]]) for t in tokens],
       row_bbox=[min(t["x0"] for t in tokens),min(t["y0"] for t in tokens),
                 max(t["x1"] for t in tokens),max(t["y1"] for t in tokens)],
       unit_binding_basis=unit_basis,
       issues=["OCR_NEEDS_VISUAL_CELL_VALIDATION","MULTILINE_TABLE_HEADER_RECONSTRUCTED",
               "EXACT_PRINTED_ARITHMETIC_REQUIRED"],
       visual_verified=False,field_binding_verified=False,
       binding_status="REVIEW_REQUIRED")
    if extra:data.update(extra)
    return data


def lightning_detection_points(ocr,*,image_path=None,image_sha256=None):
    """Printed 防雷 detection charge matrix: 单点收费 × 检测点 = 小计.

    Allows B/C subtables on one page. Does not treat floor subtotal/summary
    as an equipment row, nor invent an ordinary purchasing price basis.
    """
    t=_boxes(ocr)
    header_indices=[i for i,x in enumerate(t) if x["text"]=="被检物名称"]
    if not header_indices:return [],["POINT_RATE_HEADER_NOT_IDENTIFIED"]
    out=[]
    notes=[]
    for hpos in header_indices:
        anchor=t[hpos]
        hy=anchor["y"]
        preceding=[z for z in t if hy-155<=z["y"]<=hy+10]
        def one(txt):
            matches=[z for z in preceding if z["text"]==txt]
            return matches[0] if len(matches)==1 else None
        header=[one("单点"),one("收费"),one("检测"),one("点"),one("小计")]
        if any(z is None for z in header):
            notes.append("POINT_RATE_EXPLICIT_MULTILINE_HEADER_MISSING")
            continue
        hprice,hprdesc,hqty,hunit,hamt=header
        # '单点收费' must be *one* printed rate column; 检测点 is the
        # printed quantity heading. x and y are derived from the actual boxes.
        if not (abs(hprice["x"]-hprdesc["x"])<26 and
                abs(hqty["x"]-hunit["x"])<26 and
                anchor["x"] < hprice["x"] < hqty["x"] < hamt["x"]):
            notes.append("POINT_RATE_HEADER_SPATIAL_CONFLICT")
            continue
        if not any(z["text"] in ("（元）","(元)") and abs(z["x"]-hprice["x"])<42 for z in preceding):
            notes.append("POINT_RATE_MISSING_CURRENCY_HEADER")
            continue
        lower=min((t[k]["y"] for k in header_indices if t[k]["y"]>hy+5),default=float("inf"))
        end=min(lower,hy+700)
        summary=[z["y"] for z in t if hy+10<z["y"]<end and z["text"] in ("合计","小计","以上小计")]
        if summary:end=min(end,min(summary))
        if end<=hy+20:continue
        names=[z for z in t if hy+15<z["y"]<end and abs(z["x"]-anchor["x"])<58
               and z["text"] not in ("项目","类别","被检物名称")
               and any("\u4e00"<=c<="\u9fff" or c.isalpha() for c in z["text"])
               and "\ufffd" not in z["text"]]
        for n in names:
            p=_unique(t,hprice["x"],n["y"],numeric=True,dx=34,dy=26)
            q=_unique(t,hqty["x"],n["y"],numeric=True,dx=34,dy=26)
            a=_unique(t,hamt["x"],n["y"],numeric=True,dx=42,dy=26)
            if None in (p,q,a):continue
            if arithmetic(q["text"],p["text"],a["text"])!="PASS":
                notes.append({"item":n["text"],"reason":"POINT_RATE_PRINTED_ARITHMETIC_NOT_PASS"})
                continue
            # Printed formula (20×70) in a separate column is *additional*
            # source evidence. Never fill or infer a missing number from it.
            mids=[z for z in t if hqty["x"]+30<z["x"]<hamt["x"]-30 and
                    abs(z["y"]-n["y"])<25 and "×" in z["text"]]
            expected=f"{p['text']}×{q['text']}"
            formula=next((z for z in mids if z["text"].replace(" ","")==expected),None)
            if formula is None:
                notes.append({"item":n["text"],"reason":"POINT_RATE_PRINTED_FORMULA_NOT_PROVED"})
                continue
            detail=[n,p,q,a,formula]
            ev=_evidence("POINT_DETECTION_SERVICE_PRICE",header+[anchor],detail,
                         "PRINTED_DETECTION_POINT_COUNT_HEADING",
                         extra=dict(print_rate_column="单点收费（元）",
                                    print_quantity_column="检测点",
                                    print_amount_column="小计（元）",
                                    printed_formula=expected,
                                    source_price_basis="DETECTION_POINT_FEE",
                                    image_path=str(image_path) if image_path else None,
                                    image_sha256=image_sha256))
            out.append(dict(row_index=len(out)+1,group_index=0,
                            item_name=n["text"],project_feature=None,
                            unit="点",quantity=q["text"],unit_price=p["text"],
                            amount=a["text"],arithmetic_status="PASS",
                            binding_status="REVIEW_REQUIRED",
                            evidence=ev))
    if not out:notes.append("POINT_RATE_NO_UNAMBIGUOUS_PRICED_DETAIL")
    return out,notes


def rotated_service_items(ocr,*,image_path=None,image_sha256=None):
    """Rotated equipment + maintenance bill with service lines on right.

    Deliberately rejects equipment group prices where the left grouped
    description is *not* on the same baseline as the price row.
    """
    t=_boxes(ocr)
    required=("服务内容","单位","数量","单价(元)","总价(元)","主要参数")
    h={}
    for label in required:
        candidates=[z for z in t if z["text"]==label]
        if len(candidates)!=1:return [],["ROTATED_SERVICE_EXPLICIT_HEADER_MISSING"]
        h[label]=candidates[0]
    if not (h["服务内容"]["x"]<h["单位"]["x"]<h["数量"]["x"]<
            h["单价(元)"]["x"]<h["总价(元)"]["x"] and
            abs(h["服务内容"]["y"]-h["数量"]["y"])<55):
        return [],["ROTATED_SERVICE_COLUMN_LAYOUT_CONFLICT"]
    # Only explicit service phrases in the printed detail column. The first
    # and fourth equipment prices have no safe same-row quoted item label.
    # Narrow *printed service-action* labels, not the equipment/technical
    # parameter values occupying the same broad column (e.g. 设计压力...).
    service_label=re.compile(r".{2,36}(?:补气|施工费|安装费|人工费|维修费|维护费|调试费|检测费|保养费)")
    items=[z for z in t if service_label.fullmatch(z["text"])
           and h["数量"]["y"]+45<z["y"]<h["数量"]["y"]+400
           and abs(z["x"]-h["主要参数"]["x"])<34]
    result=[]
    for name in sorted(items,key=lambda z:z["y"]):
        u=_unique(t,h["单位"]["x"],name["y"],dx=38,dy=23)
        q=_unique(t,h["数量"]["x"],name["y"],dx=35,dy=23,numeric=True)
        p=_unique(t,h["单价(元)"]["x"],name["y"],dx=42,dy=23,numeric=True)
        a=_unique(t,h["总价(元)"]["x"],name["y"],dx=42,dy=23,numeric=True)
        if None in (u,q,p,a) or u["text"] not in ("套","台","个","项"):continue
        if arithmetic(q["text"],p["text"],a["text"])!="PASS":continue
        tokens=[name,u,q,p,a]
        evidence=_evidence("ROTATED_MAINTENANCE_LINE_PRICE",list(h.values()),tokens,
                           "PRINTED_UNIT_COLUMN",extra=dict(
                           image_path=str(image_path) if image_path else None,
                           image_sha256=image_sha256,
                           service_context="EQUIPMENT_SERVICE_PRICING_TABLE",
                           parent_equipment_mapping="REQUIRES_VISUAL_GROUP_REVIEW",
                           separate_equipment_price_rows_not_recovered=True))
        result.append(dict(row_index=len(result)+1,group_index=0,
                           item_name=name["text"],project_feature=None,
                           unit=u["text"],quantity=q["text"],unit_price=p["text"],
                           amount=a["text"],arithmetic_status="PASS",
                           binding_status="REVIEW_REQUIRED",evidence=evidence))
    return result,([] if result else ["ROTATED_SERVICE_NO_SAFE_ROW_BINDINGS"])


def advanced_table_rows(ocr,*,image_path=None,image_sha256=None):
    rows,notes=lightning_detection_points(ocr,image_path=image_path,image_sha256=image_sha256)
    if rows:return rows,notes
    return rotated_service_items(ocr,image_path=image_path,image_sha256=image_sha256)

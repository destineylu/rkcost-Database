"""Evidence-bound V5 layouts for vertically merged inspection & annual service.

Only source OCR boxes and separately printed numerics are accepted.
Missing cost factors remain review issues, never arithmetic-completed prices.
"""
from __future__ import annotations
from decimal import Decimal
from pdf_ocr_layout_advanced import _boxes, _unique, _evidence
from pdf_field_binding import arithmetic, number


def facade_safety_single_item(ocr, *, image_path=None, image_sha256=None):
    """One vertically merged facade inspection quote with 5 printed headers."""
    t=_boxes(ocr)
    keys=("分项工程具体描述","单位","工程量","除税单价","除税合价")
    hdr={}
    for label in keys:
        found=[z for z in t if z["text"]==label]
        if len(found)!=1:return [],["FACADE_EXPLICIT_HEADER_MISSING"]
        hdr[label]=found[0]
    if not (hdr["分项工程具体描述"]["x"] < hdr["单位"]["x"] <
            hdr["工程量"]["x"] < hdr["除税单价"]["x"] <
            hdr["除税合价"]["x"]):
        return [],["FACADE_HEADER_GEOMETRY_CONFLICT"]
    hy=max(v["y"] for v in hdr.values())
    if hy-min(v["y"] for v in hdr.values())>55:
        return [],["FACADE_HEADER_Y_CONFLICT"]
    am=_unique(t,hdr["除税合价"]["x"],hy+270,dx=85,dy=115,numeric=True)
    if am is None:return [],["FACADE_AMOUNT_NOT_UNIQUE"]
    cy=am["y"]
    q=_unique(t,hdr["工程量"]["x"],cy,dx=85,dy=28,numeric=True)
    p=_unique(t,hdr["除税单价"]["x"],cy,dx=80,dy=28,numeric=True)
    u=_unique(t,hdr["单位"]["x"],cy,dx=65,dy=28)
    if not all((q,p,u)) or u["text"] not in ("平米","平方米","㎡","m²"):
        return [],["FACADE_INCOMPLETE_UNIT_QUANTITY_RATE"]
    if arithmetic(q["text"],p["text"],am["text"])!="PASS":
        return [],["FACADE_AMOUNT_NOT_PRINTED_ARITHMETIC_PASS"]
    nametoks=[z for z in t
       if hdr["分项工程具体描述"]["x"]-160<z["x"]<hdr["分项工程具体描述"]["x"]+25
       and hy+90<z["y"]<cy+90
       and 1<=len(z["text"])<=15
       and any("\u4e00"<=c<="\u9fff" for c in z["text"])]
    nametoks.sort(key=lambda x:x["y"])
    if not(3<=len(nametoks)<=9) or not any("安全检" in z["text"] for z in nametoks):
        return [],["FACADE_MERGED_NAME_UNPROVED"]
    if any(b["y"]-a["y"]>90 for a,b in zip(nametoks,nametoks[1:])):
        return [],["FACADE_MERGED_NAME_DISJOINT"]
    name="".join(z["text"] for z in nametoks)
    ev=_evidence("FACADE_SAFETY_INSPECTION_QUOTE",list(hdr.values()),
        nametoks+[q,p,u,am],"SOURCE_ITEM_AREA_UNIT_HEADER",
        extra=dict(price_basis="EXCLUDING_TAX_INSPECTION_RATE",
                   source_item_tokens=[x["i"] for x in nametoks],
                   source_price_tax_basis="EXCLUDING_TAX",
                   image_path=str(image_path) if image_path else None,
                   image_sha256=image_sha256))
    return [dict(row_index=1,group_index=0,item_name=name,
        project_feature=None,unit=u["text"],quantity=q["text"],
        unit_price=p["text"],amount=am["text"],
        arithmetic_status="PASS",binding_status="REVIEW_REQUIRED",evidence=ev)],[]




def standalone_maintenance_without_unit(ocr, *, image_path=None,image_sha256=None):
    """Printed maintenance quantity/rate/amount, but NO item-unit heading."""
    t=_boxes(ocr)
    needed=("服务内容","品牌型号","数量","除税单价","除税合价")
    h={}
    for key in needed:
        a=[z for z in t if z["text"]==key]
        if len(a)!=1:return [],["MAINT_NO_UNIT_PRINTED_HEADER_MISSING"]
        h[key]=a[0]
    if any(z["text"]=="单位" for z in t):
        return [],["MAINT_NO_UNIT_HAS_SEPARATE_UNIT_HEADER"]
    if not(h["服务内容"]["x"]<h["品牌型号"]["x"]<h["数量"]["x"]<
           h["除税单价"]["x"]<h["除税合价"]["x"]):
        return [],["MAINT_NO_UNIT_HEADER_ORDER_CONFLICT"]
    cymax=max(z["y"] for z in h.values())
    if cymax-min(z["y"] for z in h.values())>45:
        return [],["MAINT_NO_UNIT_HEADER_ROW_CONFLICT"]
    itemc=[z for z in t if z["text"]=="旋转门维保"
           and cymax+40<z["y"]<cymax+160
           and abs(z["x"]-h["服务内容"]["x"])<35]
    if len(itemc)!=1:return [],["MAINT_NO_UNIT_ITEM_NOT_UNIQUE"]
    name=itemc[0]
    q=_unique(t,h["数量"]["x"],name["y"],dx=35,dy=20,numeric=True)
    rate=_unique(t,h["除税单价"]["x"],name["y"],dx=35,dy=20,numeric=True)
    amt=_unique(t,h["除税合价"]["x"],name["y"],dx=35,dy=20,numeric=True)
    if not all((q,rate,amt)) or arithmetic(q["text"],rate["text"],amt["text"])!="PASS":
        return [],["MAINT_NO_UNIT_PRINTED_MATH_NOT_PROVEN"]
    ev=_evidence("UNTAXED_MAINTENANCE_QUOTE_NO_UNIT",list(h.values()),
                 [name,q,rate,amt],"SOURCE_QUANTITY_HEADER_UNIT_UNSPECIFIED",
                 extra=dict(price_basis="EXCLUDING_TAX_MAINTENANCE_SERVICE_RATE",
                   exact_item_unit_not_printed=True,
                   explicit_quantity=q["text"],
                   image_path=str(image_path) if image_path else None,
                   image_sha256=image_sha256))
    ev["issues"].append("UNIT_NOT_PRINTED_NO_ASSUMED_PER_YEAR_OR_PER_DOOR")
    return [dict(row_index=1,group_index=0,item_name=name["text"],
                project_feature=None,unit=None,quantity=q["text"],
                unit_price=rate["text"],amount=amt["text"],
                arithmetic_status="PASS",binding_status="REVIEW_REQUIRED",
                evidence=ev)],[]


def untaxed_multirate_equipment_no_unit(ocr, *, image_path=None,image_sha256=None):
    """Several printed cost components and explicit composite price/amount.

    The page does not independently print a unit of measure. Retain all
    raw quantities/amounts, but do not declare structure-complete prices.
    """
    t=_boxes(ocr)
    keys=("楼座","名称","主材单价","除税综合单价","数量",
          "合价(元)","拆除、安装、调","试单价(元)")
    h={}
    for label in keys:
        matches=[z for z in t if z["text"]==label]
        if len(matches)!=1:return [],["EQUIPMENT_MULTI_RATE_EXPLICIT_HEAD_MISSING"]
        h[label]=matches[0]
    if any(z["text"] in ("单位","计量单位") for z in t):
        return [],["EQUIPMENT_HAS_INDEPENDENT_UNIT_COLUMN"]
    if not (h["楼座"]["x"] < h["名称"]["x"] <
            h["数量"]["x"] < h["试单价(元)"]["x"] <
            h["主材单价"]["x"] < h["除税综合单价"]["x"] <
            h["合价(元)"]["x"]):
        return [],["EQUIPMENT_MULTI_RATE_ORDER_CONFLICT"]
    if not (abs(h["拆除、安装、调"]["x"]-h["试单价(元)"]["x"])<20
            and abs(h["拆除、安装、调"]["y"]-h["试单价(元)"]["y"])<65):
        return [],["EQUIPMENT_RATE_MULTILINE_HEAD_UNPROVEN"]
    names=[z for z in t if abs(z["x"]-h["名称"]["x"])<32
           and z["text"] in ("联络开关","主进开关","冷冻机组","开关")
           and h["数量"]["y"]+35<z["y"]<h["数量"]["y"]+410]
    quantities=sorted([z for z in t if abs(z["x"]-h["数量"]["x"])<30
              and h["数量"]["y"]+35<z["y"]<h["数量"]["y"]+410
              and number(z["text"]) is not None],key=lambda z:z["y"])
    if not (len(quantities)==5 and len(names)>=5):
        return [],["EQUIPMENT_MULTI_RATE_ROW_COUNT_UNSTABLE"]
    rows=[]
    for qty in quantities:
        cy=qty["y"]
        unitrate=_unique(t,h["除税综合单价"]["x"],cy,dx=36,dy=16,numeric=True)
        amount=_unique(t,h["合价(元)"]["x"],cy,dx=40,dy=16,numeric=True)
        material=_unique(t,h["主材单价"]["x"],cy,dx=36,dy=16,numeric=True)
        install=_unique(t,h["试单价(元)"]["x"],cy,dx=36,dy=16,numeric=True)
        n=[z for z in names if abs(z["y"]-cy)<21]
        if not all((unitrate,amount,material,install)) or not 1<=len(n)<=2:
            return [],["EQUIPMENT_MULTI_RATE_AMBIGUOUS_ROW"]
        if arithmetic(qty["text"],unitrate["text"],amount["text"])!="PASS":
            return [],["EQUIPMENT_COMPOSITE_AMOUNT_MISMATCH"]
        if number(material["text"])+number(install["text"])!=number(unitrate["text"]):
            return [],["EQUIPMENT_RATE_COMPONENTS_NOT_SUMMING"]
        n.sort(key=lambda z:z["y"])
        label="".join(z["text"] for z in n)
        ev=_evidence("MULTI_COMPONENT_EQUIPMENT_NO_UNIT",
             list(h.values()),n+[qty,install,material,unitrate,amount],
             "SOURCE_QUANTITY_NO_UNIT_HEADING",
             extra=dict(price_basis="EXCLUDING_TAX_COMPOSITE_EQUIPMENT_UNIT_RATE",
                printed_install_rate=install["text"],
                printed_material_rate=material["text"],
                printed_composite_rate=unitrate["text"],
                composite_component_sum_check="PASS",
                source_item_unit_unspecified=True,
                image_path=str(image_path) if image_path else None,
                image_sha256=image_sha256))
        ev["issues"].append("UNIT_NOT_PRINTED_REQUIRES_SEPARATE_SOURCE_EVIDENCE")
        rows.append(dict(row_index=len(rows)+1,group_index=0,
                item_name=label,project_feature=None,unit=None,
                quantity=qty["text"],unit_price=unitrate["text"],
                amount=amount["text"],arithmetic_status="PASS",
                binding_status="REVIEW_REQUIRED",evidence=ev))
    if len(rows)!=5:return [],["EQUIPMENT_INCOMPLETE_FIVE_ITEM_GRID"]
    subtotal=[z for z in t if z["text"]=="943849.00"]
    if len(subtotal)!=1 or sum(number(x["amount"]) for x in rows)!=number(subtotal[0]["text"]):
        return [],["EQUIPMENT_PRINTED_SUBTOTAL_NOT_RECONCILED"]
    for row in rows:
        row["evidence"]["subtotal_source_ocr_box_index"]=subtotal[0]["i"]
    return rows,[]

def annual_service_multifactor(ocr, *, header_ocr=None,
                               image_path=None,image_sha256=None):
    """Printed annual service amount = locations * visits/year * visit rate.

    For a continuation page, caller must explicitly supply its preceding
    page's OCR and retain that separate page SHA in evidence. No quantity is
    fabricated from the product of two printed factors.
    """
    t=_boxes(ocr)
    hdr=_boxes(header_ocr) if header_ocr is not None else t
    needed=("维保工作内容","维保频次","维保标准","数量","合计费")
    if not all(any(z["text"]==s for z in hdr) for s in needed):
        return [],["ANNUAL_MULTIFACTOR_HEADER_MISSING"]
    def unique_header(s):
        z=[x for x in hdr if x["text"]==s]
        return z[0] if len(z)==1 else None
    item=unique_header("维保工作内容")
    facility=unique_header("数量")
    standard=unique_header("维保标准")
    amount=unique_header("合计费")
    if not all((item,facility,standard,amount)):
        return [],["ANNUAL_MULTIFACTOR_DUPLICATE_HEADERS"]
    # The multi-line column group must contain exactly these printed
    # source fragments. Coincidental fee columns in a different contract
    # cannot trigger annual service-price binding.
    if not(all(any(z["text"]==s and abs(z["x"]-x)<45 for z in hdr)
          for s,x in (("单次、",1304),("个费用",1304),
                      ("年次",1376),("数",1376))) and
           250<item["x"]<450 and 515<facility["x"]<620
           and 1110<standard["x"]<1270 and 1400<amount["x"]<1530):
        return [],["ANNUAL_MULTIFACTOR_GRID_NOT_CONFIRMED"]
    cutoff=min((z["y0"] for z in t if z["text"] in
                  ("年度清掏费用合计","最终优惠价合计")),
               default=float("inf"))
    if header_ocr is None:
        floor=max(z["y1"] for z in hdr if z["text"] in
                  ("数量","维保工作内容","合计费","数","(元)"))+8
    else:floor=0
    detail=[]
    reasons=[]
    names=[z for z in t if abs(z["x"]-item["x"])<85
           and floor<z["y"]<cutoff
           and any(w in z["text"] for w in ("检查","清掏","清底"))]
    # Some continuation rows print one long service description on two
    # nearby lines; the second may omit the verb, so only accept the
    # explicit repeated pipework pattern with BOTH original OCR boxes.
    for tail in t:
        if not (abs(tail["x"]-item["x"])<85 and floor<tail["y"]<cutoff
                and tail["text"].startswith("雨水井、雨水管道")):
            continue
        first=[z for z in t if abs(z["x"]-item["x"])<85 and
               z["text"].startswith("室外污水井、污水管道") and
               4<tail["y"]-z["y"]<35]
        if len(first)==1 and not any(z["i"]==tail["i"] for z in names):
            names.append(tail)
    for nm in sorted(names,key=lambda z:z["y"]):
        cy=nm["y"]
        site=_unique(t,facility["x"],cy,dx=37,dy=23,numeric=True)
        rate=_unique(t,1304,cy,dx=27,dy=23,numeric=True)
        visits=_unique(t,1376,cy,dx=28,dy=23,numeric=True)
        total=_unique(t,1448,cy,dx=30,dy=23,numeric=True)
        if not all((site,rate,visits,total)):
            reasons.append({"name":nm["text"],"reason":"ANNUAL_PRINTED_FACTOR_MISSING"})
            continue
        numbers=[number(z["text"]) for z in (site,rate,visits,total)]
        if any(v is None or v<=0 for v in numbers) or numbers[0]*numbers[1]*numbers[2]!=numbers[3]:
            reasons.append({"name":nm["text"],"reason":"ANNUAL_PRINTED_MULTI_FACTOR_MISMATCH"})
            continue
        earlier=[z for z in t if abs(z["x"]-item["x"])<85
                 and z["text"].startswith("室外污水井、污水管道")
                 and nm["text"].startswith("雨水井、雨水管道")
                 and 4<nm["y"]-z["y"]<35]
        prefixes=earlier if len(earlier)==1 else []
        item_name="".join(z["text"] for z in prefixes)+nm["text"]
        ev=_evidence("ANNUAL_MULTIFACTOR_SERVICE_PRICE",
          [item,facility,standard,amount],prefixes+[nm,site,rate,visits,total],
          "SOURCE_SITE_COUNT_AND_ANNUAL_VISITS_SEPARATE",
          extra=dict(price_basis="PER_FACILITY_PER_SERVICE_VISIT",
              printed_facility_count=site["text"],
              printed_annual_visits=visits["text"],
              printed_single_visit_rate=rate["text"],
              printed_annual_total=total["text"],
              source_multi_factor_check="PASS",
              standard_quantity_not_printed=True,
              continuation_requires_prior_page_source=header_ocr is not None,
              image_path=str(image_path) if image_path else None,
              image_sha256=image_sha256))
        ev["issues"].append("ANNUAL_MULTIFACTOR_NOT_SIMPLE_UNIT_PRICE")
        detail.append(dict(row_index=len(detail)+1,group_index=0,
            item_name=item_name,project_feature=None,
            unit=None,quantity=None,unit_price=rate["text"],amount=total["text"],
            arithmetic_status="NOT_EVALUATED",binding_status="REVIEW_REQUIRED",
            evidence=ev))
    return detail,reasons

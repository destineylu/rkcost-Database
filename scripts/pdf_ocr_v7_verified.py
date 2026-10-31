"""V7 narrow source-image evidence rescue; AI observations, never approved prices."""
from __future__ import annotations
from decimal import Decimal
from pathlib import Path
import hashlib
from pdf_field_binding import number,arithmetic
from pdf_ocr_layout_advanced import _boxes,_unique,_evidence

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def pixel_proof(audit,ocr,image_path,image_sha,expected):
    if not audit or audit.get("human_approved") is not False:return False
    if audit.get("review_type")!="AI_PIXEL_SOURCE_SQUARE_METRE_NOT_HUMAN_SIGNOFF":return False
    if audit.get("corrected_unit")!="m²" or audit.get("original_page_image_sha256")!=image_sha:return False
    if not image_path or not Path(image_path).is_file() or sha(image_path)!=image_sha:return False
    f=Path(audit.get("source_crop_path",""))
    if not f.is_file() or sha(f)!=audit.get("source_crop_sha256"):return False
    if sorted(set(expected))!=sorted(set(audit.get("ocr_corrupt_unit_literals",[]))):return False
    return all(z in ocr.get("rec_texts",[]) for z in expected)

def rec(name,unit,q,price,amount,ev,i,status=None):
    return dict(row_index=i,group_index=0,item_name=name,project_feature=None,
        unit=unit,quantity=q,unit_price=price,amount=amount,
        arithmetic_status=status or arithmetic(q,price,amount),
        binding_status="REVIEW_REQUIRED",evidence=ev)

def _headers(tokens,names):
    result={}
    for n in names:
        x=[z for z in tokens if z["text"]==n]
        if len(x)!=1:return None
        result[n]=x[0]
    return result



def stamped_equipment_rate_without_qty(ocr,*,image_path=None,image_sha256=None):
    t=_boxes(ocr)
    h=_headers(t,("设备名称","单位","含税单价","数量","含税金额"))
    if not h or not(h["设备名称"]["x"]<h["单位"]["x"]<
      h["含税单价"]["x"]<h["数量"]["x"]<h["含税金额"]["x"]):
        return [],["PARKING_EQUIPMENT_HEADER_ORDER_UNPROVED"]
    names=[z for z in t if z["text"]=="道闸闸杆" and abs(z["x"]-h["设备名称"]["x"])<36]
    if len(names)!=1:return [],["PARKING_ITEM_NOT_UNIQUE"]
    item=names[0]
    units=[z for z in t if z["text"]=="根" and
           abs(z["x"]-h["单位"]["x"])<38 and abs(z["y"]-item["y"])<22]
    prices=[z for z in t if z["text"]=="2000" and
            abs(z["x"]-h["含税单价"]["x"])<36 and abs(z["y"]-item["y"])<22]
    quantities=[z for z in t if abs(z["x"]-h["数量"]["x"])<35
                and abs(z["y"]-item["y"])<24 and number(z["text"]) is not None]
    subtotals=[z for z in t if z["text"] in ("￥2,000.00","¥2,000.00")
               and h["含税金额"]["x"]-70<z["x"]<h["含税金额"]["x"]+70
               and item["y"]+35<z["y"]<item["y"]+100]
    if len(units)!=1 or len(prices)!=1 or quantities or len(subtotals)!=1:
        return [],["PARKING_SOURCE_RATE_SUBTOTAL_OR_OBSCURED_QTY_NOT_PROVED"]
    ev=_evidence("PARKING_UNIT_RATE_ONLY_STAMP_QUANTITY_OBSCURED",
        list(h.values()),[item,units[0],prices[0],subtotals[0]],
        "PRINTED_ITEM_UNIT_RATE_AND_SEPARATE_SUBTOTAL_ONLY",
        extra=dict(quantity_unreadable_under_stamp=True,
             source_subtotal_not_independent_line_amount=subtotals[0]["text"],
             rate_tax_basis="PRINTED_INCLUDING_13_PERCENT_VAT",
             no_quantity_inference_allowed=True,
             original_ocr_unmodified=True,
             image_sha256=image_sha256))
    ev["issues"].append("QUANTITY_STAMPED_OUT_NO_AMOUNT_AS_ITEM_PRICE")
    return [rec(item["text"],units[0]["text"],None,prices[0]["text"],
                None,ev,1,"NOT_EVALUATED")],[]

def signage_component_rates(ocr,*,image_path=None,image_sha256=None):
    t=_boxes(ocr)
    h=_headers(t,("名称","数量","合计","材料费","人工费"))
    if not h or not(h["名称"]["x"]<h["数量"]["x"]<h["材料费"]["x"]
                    <h["人工费"]["x"]<h["合计"]["x"]):
        return [],["SIGNAGE_COMPONENT_HEADER_NOT_PROVED"]
    configs=(("新信息墙面印刷15处","27.36","140.00","160.00","8208.00",None),
             ("吊牌","1.00","1800.00","1600.00","3400.00","个"))
    rows=[]
    for label,qtxt,ma,la,atxt,unit in configs:
        names=[z for z in t if z["text"]==label]
        if len(names)!=1:return [],["SIGNAGE_ITEM_LABEL_NOT_UNIQUE"]
        nm=names[0];cy=nm["y"]
        qty=[z for z in t if z["text"]==qtxt and abs(z["x"]-h["数量"]["x"])<47
             and abs(z["y"]-cy)<25]
        material=[z for z in t if z["text"]==ma and
                  abs(z["x"]-h["材料费"]["x"])<42 and abs(z["y"]-cy)<22]
        labor=[z for z in t if z["text"]==la and
               abs(z["x"]-h["人工费"]["x"])<54 and abs(z["y"]-cy)<22]
        amount=[z for z in t if z["text"]==atxt and
                abs(z["x"]-h["合计"]["x"])<46 and abs(z["y"]-cy)<22]
        if not all(len(a)==1 for a in (qty,material,labor,amount)):
            return [],["SIGNAGE_PRINTED_ROW_FACTOR_MISSING"]
        if number(qtxt)*(number(ma)+number(la))!=number(atxt):
            return [],["SIGNAGE_PRINTED_RATE_COMPONENT_MATH_FAILED"]
        unit_tokens=[]
        if unit:
            unit_tokens=[z for z in t if z["text"]=="1个" and
                         abs(z["y"]-cy)<22 and
                         h["名称"]["x"]<z["x"]<h["数量"]["x"]]
            if len(unit_tokens)<1:return [],["SIGNAGE_PRINTED_ITEM_UNIT_UNPROVEN"]
        ev=_evidence("SIGNAGE_TWO_RATE_COMPONENTS",list(h.values()),
            [nm]+qty+material+labor+amount+unit_tokens,
            "TWO_PRINTED_COMPONENT_RATES_NO_PRINTED_COMPOSITE_UNIT_RATE",
            extra=dict(source_material_rate=ma,source_labor_rate=la,
                printed_billing_qty=qtxt,source_printed_total=atxt,
                calculated_composite_rate_FOR_AUDIT_ONLY=str(number(ma)+number(la)),
                source_subtotal_validated_separately=True,
                printing_point_count_15_NOT_billing_quantity=True,
                source_billing_unit_missing=(unit is None),
                original_OCR_unmodified=True,
                image_sha256=image_sha256))
        ev["issues"].append("NO_PRINTED_COMPOSITE_UNIT_PRICE_DO_NOT_CREATE_PRICE")
        rows.append(rec(label,unit,qtxt,None,atxt,ev,len(rows)+1,"NOT_EVALUATED"))
    subtotals=[z for z in t if z["text"]=="11608.00" and
              z["y"]>max(n["y"] for n in t if n["text"] in ("吊牌","新信息墙面印刷15处"))]
    if len(subtotals)!=1 or sum(number(z["amount"]) for z in rows)!=number(subtotals[0]["text"]):
        return [],["SIGNAGE_SOURCE_SUBTOTAL_NOT_VERIFIED"]
    return rows,[]

def carpet_area(ocr,*,image_path=None,image_sha256=None,audit=None):
    if not pixel_proof(audit,ocr,image_path,image_sha256,["(m)","(RMB)/m"]):
        return [],["CARPET_REQUIRES_SOURCE_PIXEL_PROOF"]
    t=_boxes(ocr)
    h=_headers(t,("区域","面积","单价","总价"))
    if not h or not (h["区域"]["x"]<h["面积"]["x"]<h["单价"]["x"]<h["总价"]["x"]):
        return [],["CARPET_UNSAFE_PRINTED_HEADERS"]
    quantities=sorted([z for z in t if z["text"]=="130.00" and
       abs(z["x"]-h["面积"]["x"])<30 and h["面积"]["y"]+55<z["y"]<h["面积"]["y"]+265],
       key=lambda z:z["y"])
    if len(quantities)!=2:return [],["CARPET_NOT_TWO_PRICE_ROWS"]
    rows=[]
    for q in quantities:
        rate=_unique(t,h["单价"]["x"],q["y"],dx=30,dy=20,numeric=True)
        total=_unique(t,h["总价"]["x"],q["y"],dx=34,dy=20,numeric=True)
        if not rate or not total or arithmetic(q["text"],rate["text"],total["text"])!="PASS":
            return [],["CARPET_SOURCE_PRINTED_MATH_NOT_PASS"]
        if number(rate["text"])==Decimal("235"):
            label="CA-01";name="CA-01 Milliken地毯"
        elif number(rate["text"])==Decimal("10"):
            label="CA-02";name="CA-02 免胶铺装"
        else:return [],["CARPET_UNKNOWN_PRINTED_RATE_BASIS"]
        names=[z for z in t if z["text"]==label and abs(z["y"]-q["y"])<25]
        if len(names)!=1:return [],["CARPET_PRINTED_ITEM_NOT_UNIQUE"]
        ev=_evidence("PIXEL_VERIFIED_M2_CARPET_LINE",list(h.values()),
          [names[0],q,rate,total],"ORIGINAL_PIXEL_M2_OCR_CORRECTION",
          extra=dict(original_ocr_unit="(m)",original_ocr_price_heading="(RMB)/m",
            source_pixel_unit="m²",original_OCR_unmodified=True,
            printed_price_tax_basis="INCLUDES_13_PERCENT_VAT",
            image_sha256=image_sha256,pixel_crop_sha256=audit["source_crop_sha256"],
            AI_pixel_confirmed_not_engineer_approved=True))
        ev["issues"].append("SOURCE_PIXEL_UNIT_REQUIRES_ENGINEER_CONFIRMATION")
        rows.append(rec(name,"m²",q["text"],rate["text"],total["text"],ev,len(rows)+1))
    if sum(number(z["amount"]) for z in rows)!=Decimal("31850"):
        return [],["CARPET_SUM_NOT_PRINTED_TOTAL"]
    return rows,[]

def floor_composite_rates(ocr,*,image_path=None,image_sha256=None,audit=None):
    if not pixel_proof(audit,ocr,image_path,image_sha256,["$m^}$","$m^{}$"]):
        return [],["FLOOR_REQUIRES_SOURCE_PIXEL_PROOF"]
    t=_boxes(ocr)
    h=_headers(t,("地板材质","单位","材料单价","安装单价","合计单价"))
    if not h or not(h["地板材质"]["x"]<h["单位"]["x"]<h["材料单价"]["x"]<
        h["安装单价"]["x"]<h["合计单价"]["x"]):
        return [],["FLOOR_COMPOSITE_HEADER_ORDER"]
    units=sorted([z for z in t if z["text"] in ("$m^}$","$m^{}$")
            and abs(z["x"]-h["单位"]["x"])<32 and h["单位"]["y"]+25<z["y"]<
            h["单位"]["y"]+215],key=lambda z:z["y"])
    if len(units)!=3:return [],["FLOOR_EXPECT_THREE_PRINTED_RATE_ROWS"]
    rows=[]
    for u in units:
        cy=u["y"]
        cells=[_unique(t,x,cy,dx=36,dy=20,numeric=True) for x in
               (796,916,h["材料单价"]["x"],h["安装单价"]["x"],h["合计单价"]["x"])]
        if any(z is None for z in cells):return [],["FLOOR_RATE_COMPONENT_CELL_MISSING"]
        demolition,transport,material,install,composite=cells
        if sum(number(z["text"]) for z in cells[:4])!=number(composite["text"]):
            return [],["FLOOR_COMPOSITE_MATH_NOT_PASS"]
        names=[z for z in t if abs(z["x"]-h["地板材质"]["x"])<50 and
               abs(z["y"]-cy)<25 and "地板" in z["text"]]
        if len(names)!=1:return [],["FLOOR_SOURCE_NAME_NOT_PROVED"]
        tail=[z for z in t if z["text"]=="(GRC)" and
              abs(z["x"]-names[0]["x"])<40 and 0<z["y"]-cy<22]
        name=names[0]["text"]+("(GRC)" if len(tail)==1 else "")
        ev=_evidence("PIXEL_M2_FLOOR_COMPOSITE_UNIT_RATE",list(h.values()),
            [names[0],u]+cells+tail,"SOURCE_COMPOSITE_RATE_NO_PROJECT_QTY",
            extra=dict(original_unit_ocr=u["text"],proposed_pixel_unit="m²",
              source_pixel_crop_sha256=audit["source_crop_sha256"],
              printed_demolition_rate=demolition["text"],printed_transport_rate=transport["text"],
              printed_material_rate=material["text"],printed_install_rate=install["text"],
              printed_composite_unit_rate=composite["text"],
              project_quantity_not_printed=True,project_amount_not_printed=True,
              AI_pixel_confirmed_not_engineer_approved=True))
        ev["issues"].append("NO_PROJECT_QTY_OR_AMOUNT_DO_NOT_INFER")
        rows.append(rec(name,"m²",None,composite["text"],None,ev,len(rows)+1,"NOT_EVALUATED"))
    return rows,[]

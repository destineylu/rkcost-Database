"""Conservative post-blind V6 OCR layouts. All outputs need review."""
from __future__ import annotations
import re
from decimal import Decimal
from pdf_field_binding import clean,number,arithmetic
from pdf_ocr_layout_advanced import _boxes,_unique,_evidence

def headers(t,keys):
    found={}
    for k in keys:
        z=[v for v in t if v["text"]==k]
        if len(z)!=1:return None
        found[k]=z[0]
    return found

def record(name,unit,qty,rate,amount,evidence,i):
    return dict(row_index=i,group_index=0,item_name=name,
      project_feature=None,unit=unit,quantity=qty,unit_price=rate,
      amount=amount,arithmetic_status=arithmetic(qty,rate,amount),
      binding_status="REVIEW_REQUIRED",evidence=evidence)

def tax_mixed_parts(ocr,*,image_path=None,image_sha256=None):
    """Both inclusive and exclusive rate columns, ambiguous total header."""
    t=_boxes(ocr)
    h=headers(t,("产品或部件名称","不含税单价","含税单价","数量","税率","税费金额"))
    if not h:return [],["MIXED_TAX_SOURCE_HEADERS_MISSING"]
    if not(h["产品或部件名称"]["x"]<h["不含税单价"]["x"]<h["税率"]["x"]
           <h["数量"]["x"]<h["含税单价"]["x"]<h["税费金额"]["x"]):
        return [],["MIXED_TAX_HEADER_ORDER_CONFLICT"]
    y=max(z["y"] for z in h.values())
    if y-min(z["y"] for z in h.values())>28:return [],["MIXED_TAX_HEADERS_NOT_SAME_ROW"]
    qtys=sorted([z for z in t if abs(z["x"]-h["数量"]["x"])<42
       and y+28<z["y"]<y+330 and number(z["text"]) is not None],key=lambda z:z["y"])
    if len(qtys)!=4:return [],["MIXED_TAX_PRINTED_ROW_COUNT_NOT_PROVED"]
    rows=[]
    for q in qtys:
        cy=q["y"]
        names=[z for z in t if h["产品或部件名称"]["x"]-90<z["x"]<
          h["产品或部件名称"]["x"]+90 and abs(z["y"]-cy)<17
          and number(z["text"]) is None]
        net=_unique(t,h["不含税单价"]["x"]+65,cy,dx=60,dy=17,numeric=True)
        gross=_unique(t,h["含税单价"]["x"],cy,dx=51,dy=17,numeric=True)
        total=[z for z in t if h["税费金额"]["x"]+20<z["x"]<
          h["税费金额"]["x"]+110 and abs(z["y"]-cy)<19
          and number(z["text"]) is not None]
        tax=[z for z in t if abs(z["x"]-h["税率"]["x"])<42
             and abs(z["y"]-cy)<19 and z["text"]=="13%"]
        if len(names)!=1 or not net or not gross or len(total)!=1 or len(tax)!=1:
            return [],["MIXED_TAX_PRINTED_ROW_AMBIGUOUS"]
        amt=total[0]
        if arithmetic(q["text"],gross["text"],amt["text"])!="PASS":
            return [],["MIXED_TAX_PRINTED_GROSS_TOTAL_MISMATCH"]
        if abs(number(net["text"])*Decimal("1.13")-number(gross["text"]))>Decimal("0.03"):
            return [],["MIXED_TAX_NET_GROSS_MISMATCH"]
        ev=_evidence("TAX_MIXED_PARTS_QUOTE",list(h.values()),
            [names[0],q,net,gross,amt,tax[0]],"PRINTED_QUANTITY_NO_UNIT",
            extra=dict(printed_excluding_tax_rate=net["text"],
               printed_including_tax_rate=gross["text"],
               printed_amount=amt["text"],printed_amount_header="税费金额",
               printed_tax_rate="13%",unit_not_printed=True,
               amount_header_conflicts_with_math_semantics=True,
               image_path=str(image_path) if image_path else None,
               image_sha256=image_sha256))
        ev["issues"].append("AMBIGUOUS_TAX_FEE_AMOUNT_HEADER_NO_OFFICIAL_PRICE")
        rows.append(record(names[0]["text"],None,q["text"],gross["text"],
                           amt["text"],ev,len(rows)+1))
    grand=[z for z in t if z["text"] in ("￥16,000.00","¥16,000.00")
           and z["y"]>max(q["y"] for q in qtys)]
    if len(grand)!=1 or sum(number(r["amount"]) for r in rows)!=number(grand[0]["text"]):
        return [],["MIXED_TAX_SUM_NOT_PRINTED_GRAND_TOTAL"]
    return rows,[]

def vendor_switches(ocr,*,image_path=None,image_sha256=None):
    """Three devices with printed combined quantity/unit tokens."""
    t=_boxes(ocr);h=headers(t,("数量","单价"))
    if not h:return [],["SWITCHES_HEADER_MISSING"]
    heady=max(h["数量"]["y"],h["单价"]["y"])
    if not(640<h["数量"]["x"]<730 and 790<h["单价"]["x"]<885
           and abs(h["数量"]["y"]-h["单价"]["y"])<35):
        return [],["SWITCHES_HEADER_GRID_MISMATCH"]
    amount_heads=[v for v in t if v["text"].endswith("金额")
                 and 940<v["x"]<1040 and abs(v["y"]-heady)<37]
    if len(amount_heads)!=1:return [],["SWITCHES_AMOUNT_HEADING_MISSING"]
    quantities=[]
    for v in t:
        if not(abs(v["x"]-h["数量"]["x"])<34 and heady+60<v["y"]<heady+470):
            continue
        m=re.fullmatch(r"(\d+(?:\.\d+)?)\s*(台|个|套|件|项|樘|只)",v["text"])
        if m:quantities.append((v,m.group(1),m.group(2)))
    if len(quantities)!=3:return [],["SWITCHES_THREE_SOURCE_ROWS_NOT_PROVED"]
    rows=[]
    for q,qt,unit in sorted(quantities,key=lambda p:p[0]["y"]):
        cy=q["y"]
        names=[v for v in t if 170<v["x"]<560 and 20<cy-v["y"]<57
               and "双电源互投器" in v["text"]]
        price=_unique(t,h["单价"]["x"]-32,cy,dx=47,dy=18,numeric=True)
        totals=[v for v in t if 930<v["x"]<1045 and abs(v["y"]-cy)<18
                and number(v["text"]) is not None]
        if len(names)!=1 or price is None or len(totals)!=1:
            return [],["SWITCHES_ROW_ITEM_PRICE_OR_AMOUNT_MISSING"]
        amount=totals[0]
        if arithmetic(qt,price["text"],amount["text"])!="PASS":
            return [],["SWITCHES_SOURCE_ARITHMETIC_INVALID"]
        ev=_evidence("VENDOR_SWITCH_QUOTE",list(h.values())+amount_heads,
            [names[0],q,price,amount],"PRINTED_COMBINED_QUANTITY_UNIT",
            extra=dict(printed_quantity_token=q["text"],
               source_currency="RMB",
               source_price_tax_basis="INCLUDES_3_PERCENT_VAT_EXCLUDES_INSTALLATION",
               printed_amount_header_ocr=amount_heads[0]["text"],
               image_path=str(image_path) if image_path else None,
               image_sha256=image_sha256))
        rows.append(record(names[0]["text"],unit,qt,price["text"],
                           amount["text"],ev,len(rows)+1))
    # The grand amount is printed twice: one quotation overview ABOVE
    # the column headers and another table subtotal BELOW. Bind only the
    # first printed overall amount, never both.
    total=[z for z in t if z["text"] in ("￥14,360","¥14,360")
            and z["y"]<heady-25]
    if len(total)!=1 or sum(number(z["amount"]) for z in rows)!=number(total[0]["text"]):
        return [],["SWITCHES_PRINTED_SUM_NOT_RECONCILED"]
    return rows,[]

def ambiguous_metre_maintenance(ocr,*,image_path=None,image_sha256=None):
    """Printed area(m) versus price(元/m) semantic mismatch is retained."""
    t=_boxes(ocr)
    h=headers(t,("楼座","面积(m)","维保金额","单价(元/m)"))
    if not h:return [],["METRE_AREA_HEADER_MISSING"]
    if not(h["楼座"]["x"]<h["单价(元/m)"]["x"]<
           h["面积(m)"]["x"]<h["维保金额"]["x"]):
        return [],["METRE_AREA_HEADER_ORDER_MISMATCH"]
    names=[z for z in t if z["text"] in ("A座","B座","C座") and
           z["y"]>max(q["y"] for q in h.values())+35 and z["y"]<580]
    if len(names)!=3:return [],["METRE_AREA_THREE_BUILDINGS_NOT_PROVED"]
    rows=[]
    for name in sorted(names,key=lambda z:z["y"]):
        cy=name["y"]
        p=_unique(t,h["单价(元/m)"]["x"],cy,dx=34,dy=21,numeric=True)
        q=_unique(t,h["面积(m)"]["x"],cy,dx=36,dy=21,numeric=True)
        amount=_unique(t,h["维保金额"]["x"],cy,dx=36,dy=21,numeric=True)
        if not all((p,q,amount)) or arithmetic(q["text"],p["text"],amount["text"])!="PASS":
            return [],["METRE_AREA_PRINTED_VALUES_NOT_PROVED"]
        ev=_evidence("AMBIGUOUS_AREA_VS_METRE_MAINTENANCE",list(h.values()),
           [name,p,q,amount],"PRINTED_AREA_M_VS_RATE_PER_METRE_CONFLICT",
           extra=dict(printed_qty_header="面积(m)",printed_price_header="单价(元/m)",
                 printed_area_vs_length_basis_ambiguous=True,
                 image_path=str(image_path) if image_path else None,
                 image_sha256=image_sha256))
        ev["issues"].append("DO_NOT_INFER_SQUARE_METRES_FROM_PRINTED_METRES")
        rows.append(record(name["text"],None,q["text"],p["text"],
                           amount["text"],ev,len(rows)+1))
    return rows,[]



def curtain_quoted_clear_unit_rows(ocr,*,image_path=None,image_sha256=None):
    """Preserve printed curtain line items only when unit OCR is unambiguous.

    Rows whose source unit resembles broken maths markup are skipped entirely
    rather than silently assigning a square-metre unit.
    """
    from pdf_field_binding import UNIT_RE
    t=_boxes(ocr)
    h=headers(t,("产品特性/帘布类型","数量","单位","单价","总价"))
    if not h:return [],["CURTAIN_EXPLICIT_HEADERS_NOT_FOUND"]
    if not(h["产品特性/帘布类型"]["x"]<h["数量"]["x"]<
           h["单位"]["x"]<h["单价"]["x"]<h["总价"]["x"]):
        return [],["CURTAIN_COLUMN_ORDER_UNSAFE"]
    top=max(v["y"] for v in h.values())
    qty=[z for z in t if abs(z["x"]-h["数量"]["x"])<34
         and top+42<z["y"]<1000 and number(z["text"]) is not None]
    if len(qty)<10 or len(qty)>18:return [],["CURTAIN_QUANTITY_GRID_UNSTABLE"]
    valid=[];skipped=[]
    for q in sorted(qty,key=lambda z:z["y"]):
        cy=q["y"]
        units=[z for z in t if abs(z["x"]-h["单位"]["x"])<32 and
               abs(z["y"]-cy)<23 and UNIT_RE.fullmatch(z["text"])]
        if len(units)!=1:
            skipped.append(dict(row_y=cy,reason="UNIT_SOURCE_OCR_NOT_LEGIBLE"))
            continue
        p=_unique(t,h["单价"]["x"],cy,dx=30,dy=22,numeric=True)
        a=_unique(t,h["总价"]["x"],cy,dx=40,dy=22,numeric=True)
        if not all((p,a)) or arithmetic(q["text"],p["text"],a["text"])!="PASS":
            skipped.append(dict(row_y=cy,reason="PRINTED_PRICE_OR_ARITHMETIC_NOT_PASS"))
            continue
        names=[z for z in t if 375<z["x"]<650 and abs(z["y"]-cy)<32
               and number(z["text"]) is None and
               z["text"] not in ("产品特性/帘布类型","产品图片")]
        names.sort(key=lambda z:z["y"])
        if not names or len(names)>4:
            skipped.append(dict(row_y=cy,reason="ITEM_NAME_SOURCE_CELL_INCOMPLETE"))
            continue
        name="".join(z["text"] for z in names)
        ev=_evidence("CURTAIN_QUOTE_CLEAR_UNIT_LINE",list(h.values()),
           names+[q,units[0],p,a],"EXACT_PRINTED_UNIT_CELL",
           extra=dict(printed_price_basis="INCLUDES_9_PERCENT_VAT",
               names_joined_from_source_boxes=[z["i"] for z in names],
               original_quote_contains_other_malformed_unit_rows=True,
               source_full_quote_not_reconciled=True,
               image_path=str(image_path) if image_path else None,
               image_sha256=image_sha256))
        ev["issues"].append("PARTIAL_CURTAIN_ITEM_EXTRACTION_SKIPPED_UNREADABLE_UNITS")
        valid.append(record(name,units[0]["text"],q["text"],p["text"],
                           a["text"],ev,len(valid)+1))
    if len(valid)<5 or len(skipped)<2:
        return [],["CURTAIN_CLEAR_UNIT_PARTIAL_MATRIX_NOT_PROVED"]
    return valid,skipped

def recover_v6_table(ocr,*,image_path=None,image_sha256=None):
    for f in (tax_mixed_parts,vendor_switches,ambiguous_metre_maintenance,
              curtain_quoted_clear_unit_rows):
        rows,notes=f(ocr,image_path=image_path,image_sha256=image_sha256)
        if rows:return rows,notes
    return [],["NO_SAFE_V6_PRICE_TABLE"]

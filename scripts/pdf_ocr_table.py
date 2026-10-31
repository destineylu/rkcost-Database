"""Conservative spatial OCR-to-table recovery.

PP-OCRv5/v6 text boxes -> explicit table header binding -> machine-only rows.
All OCR outputs are REVIEW_REQUIRED until independent original-image review.
"""
from __future__ import annotations

from statistics import median
import re
from pdf_field_binding import role, clean, number, arithmetic, UNIT_RE, EXCLUDE_RE
from pdf_composite_unit_rate import composite_unit_rates
from pdf_ocr_layout_advanced import advanced_table_rows
from pdf_ocr_v6_specialized import recover_v6_table
from pdf_ocr_v8_rotated_annual import annual_grid_by_printed_ordinals
from pdf_ocr_v5_specialized import (
    facade_safety_single_item, annual_service_multifactor,
    standalone_maintenance_without_unit, untaxed_multirate_equipment_no_unit,
)


def reconstruct(ocr, *, image_path=None, image_sha256=None):
    raw=[]
    scores=ocr.get("rec_scores") or []
    for i,(text,coords) in enumerate(zip(ocr.get("rec_texts") or [],ocr.get("rec_boxes") or [])):
        if not isinstance(coords,(list,tuple)) or len(coords)<4:continue
        text=clean(text)
        if not text:continue
        x0,y0,x1,y1=[float(v) for v in coords[:4]]
        if x1<=x0 or y1<=y0:continue
        raw.append({"i":i,"text":text,"x0":x0,"y0":y0,"x1":x1,"y1":y1,
                    "x":(x0+x1)/2,"y":(y0+y1)/2,
                    "score":float(scores[i]) if i<len(scores) else None})
    if not raw:return [],["OCR_EMPTY_TEXT_OR_BOXES"]
    mh=median(r["y1"]-r["y0"] for r in raw)
    tolerance=max(8,min(32,mh*.65))

    # In maintenance cleaning summaries only, 位置 is the priced service
    # location (the item description), while 清洗次数 and 单次清洗 label
    # the corresponding quantity and per-cleaning charge.
    cleaning_location_context=(
        any(t["text"]=="清洗次数" for t in raw)
        and any("单次清洗" in t["text"] for t in raw))
    def header_role(value):
        if cleaning_location_context and value=="位置":
            return "item_name"
        return role(value)

    # Detect a physical header line by the conjunction of printed column labels.
    bands=[]
    for tok in sorted(raw,key=lambda z:(z["y"],z["x"])):
        if bands and abs(tok["y"]-bands[-1]["center"])<=tolerance:
            b=bands[-1];b["items"].append(tok)
            b["center"]=sum(k["y"] for k in b["items"])/len(b["items"])
        else:bands.append({"center":tok["y"],"items":[tok]})
    ranked=[]
    for band in bands[:min(len(bands),40)]:
        found={header_role(t["text"]) for t in band["items"]}
        found.discard(None)
        ranked.append((len(found.intersection({"item_name","quantity","unit","unit_price","amount"})),band))
    best_score,base=max(ranked,key=lambda z:z[0])
    if best_score<3:
        rates,notes=composite_unit_rates(ocr,image_path=image_path,image_sha256=image_sha256)
        if rates:return rates,notes
        for detector in (facade_safety_single_item,annual_service_multifactor,
                         standalone_maintenance_without_unit,untaxed_multirate_equipment_no_unit):
            special,notes=detector(ocr,image_path=image_path,image_sha256=image_sha256)
            if special:return special,notes
        v6,reasons=recover_v6_table(ocr,image_path=image_path,image_sha256=image_sha256)
        if v6:return v6,reasons
        annual,annual_notes=annual_grid_by_printed_ordinals(
            ocr,image_path=image_path,image_sha256=image_sha256)
        if annual:return annual,annual_notes
        advanced,anotes=advanced_table_rows(ocr,image_path=image_path,image_sha256=image_sha256)
        return (advanced,anotes) if advanced else ([],["OCR_HEADER_NOT_IDENTIFIED"])

    # Multi-line headers: 单价 may appear one textline above the other labels.
    # Restrict expansion to tokens recognizable as headings.
    header_toks=[]
    for tok in raw:
        if abs(tok["y"]-base["center"]) > max(42,mh*1.1):continue
        # '1.名称：铸铁排水管...' is the first data row, NOT a header.
        # Restrict header labels to compact printed column names.
        # Long, EXACT known English column names are allowed; long freeform
        # project descriptions are not column headings.
        english_header=(tok["text"].strip().lower() in (
            "product description","service description","model number",
            "unit price(rmb)","amount(rmb)"))
        short_label=((len(tok["text"])<=16 or english_header) and
                     not re.match(r"^\s*\d+\s*[.．、]",tok["text"]))
        if short_label and (header_role(tok["text"]) is not None or
            tok["text"] in ("序号","序","编号","备注","说明","产地","位置","费用构成说明/做法说明","小计") or
            tok["text"].lower().replace(" ","") in ("q(m3/h)","h(m)","n(kw)","n(rpm)")):
            header_toks.append(tok)
    # Split vertical headers in scanned BOQs: 单 / 位 printed in one column.
    # Synthesize only from actual OCR boxes with aligned x and adjacent y.
    if not any(header_role(t["text"])=="unit" for t in header_toks):
        first=[t for t in raw if t["text"]=="单" and abs(t["y"]-base["center"])<70]
        second=[t for t in raw if t["text"]=="位" and abs(t["y"]-base["center"])<110]
        pairs=[(a,b) for a in first for b in second
               if 20<b["y"]-a["y"]<105 and abs(a["x"]-b["x"])<22]
        if len(pairs)==1:
            a,b=pairs[0]
            valid_scores=[z for z in (a["score"],b["score"]) if z is not None]
            header_toks.append(dict(i=a["i"],text="单位",x=(a["x"]+b["x"])/2,
                y=base["center"],x0=min(a["x0"],b["x0"]),x1=max(a["x1"],b["x1"]),
                y0=a["y0"],y1=b["y1"],
                score=min(valid_scores) if valid_scores else None,
                header_source_indices=[a["i"],b["i"]]))
    # A vertical two-glyph 数/量 header is analogous to 单/位, common
    # in narrow BOQ columns. Only synthesize from a unique aligned pair.
    if not any(header_role(t["text"])=="quantity" for t in header_toks):
        starts=[t for t in raw if t["text"]=="数" and abs(t["y"]-base["center"])<70]
        ends=[t for t in raw if t["text"]=="量" and abs(t["y"]-base["center"])<110]
        pairs=[(a,b) for a in starts for b in ends
               if 12<b["y"]-a["y"]<105 and abs(a["x"]-b["x"])<22]
        if len(pairs)==1:
            a,b=pairs[0]
            scores=[z for z in (a["score"],b["score"]) if z is not None]
            header_toks.append(dict(i=a["i"],text="数量",x=(a["x"]+b["x"])/2,
                y=base["center"],x0=min(a["x0"],b["x0"]),x1=max(a["x1"],b["x1"]),
                y0=a["y0"],y1=b["y1"],
                score=min(scores) if scores else None,
                header_source_indices=[a["i"],b["i"]]))
    if not header_toks:return [],["OCR_HEADER_NOT_IDENTIFIED"]
    # A spanning top-level `工程量` over an explicit lower `数量` cell is
    # a GROUP caption, not a second independent quantity column. Suppress
    # only when its source box is physically above, near, and unique. Never
    # merge distinct quantity columns in multi-vendor comparison tables.
    exact_qty=[t for t in header_toks if t["text"]=="数量"]
    umbrellas=[t for t in header_toks if t["text"]=="工程量"]
    if len(exact_qty)==len(umbrellas)==1:
        q,g=exact_qty[0],umbrellas[0]
        if 9<q["y"]-g["y"]<80 and abs(q["x"]-g["x"])<160:
            header_toks=[t for t in header_toks if t is not g]
    # Collapse 2-level header tokens with same horizontal center and same role;
    # preserve separate quantities/prices in comparison tables.
    header_toks.sort(key=lambda t:(t["x"],t["y"]))
    columns=[]
    for tok in header_toks:
        r=header_role(tok["text"]) or ("amount" if tok["text"]=="小计" else None)
        if columns and abs(columns[-1]["x"]-tok["x"])<7 and columns[-1]["role"]==r:
            continue
        columns.append({"role":r,"x":tok["x"],"token":tok})
    columns.sort(key=lambda c:c["x"])
    groups={r:[i for i,c in enumerate(columns) if c["role"]==r]
            for r in ("item_name","unit","quantity","unit_price","amount","spec","brand")}
    # Narrow contracts sometimes embed an item or its unit in a PRINTED
    # header. These are not generic guesses: accept only explicit evidence.
    implicit_unit=None
    item_from_heading=None
    if not groups["unit"] and groups["quantity"]:
        qhead=columns[groups["quantity"][0]]["token"]["text"]
        if qhead in ("台数","清洗次数"):
            implicit_unit=("次" if qhead=="清洗次数" else "台")
        elif qhead=="每月所需数量":
            implicit_unit="QUANTITY_TOKEN_KG"
        elif qhead=="数量单位":
            implicit_unit="QUANTITY_TOKEN_ENUMERATED"
    if not groups["item_name"] and groups["unit"] and groups["quantity"] and groups["unit_price"]:
        price_head=columns[groups["unit_price"][0]]["token"]["text"]
        # A self-descriptive per-item price heading may supply the item name
        # when the table has no separate 项目名称 column. Require an explicit
        # construction/service verb, never infer one from a bare 单价 heading.
        label=price_head.split("单价",1)[0].strip()
        if re.fullmatch(r".{2,25}(?:更换|维修|采购|安装|施工|清洗|供货)",label):
            item_from_heading=label
    if not (groups["item_name"] or item_from_heading) or not (
            groups["unit"] or implicit_unit) or not groups["quantity"] or not (
            groups["unit_price"] or groups["amount"]):
        rates,notes=composite_unit_rates(ocr,image_path=image_path,image_sha256=image_sha256)
        if rates:return rates,notes
        for detector in (facade_safety_single_item,annual_service_multifactor,
                         standalone_maintenance_without_unit,untaxed_multirate_equipment_no_unit):
            special,notes=detector(ocr,image_path=image_path,image_sha256=image_sha256)
            if special:return special,notes
        v6,reasons=recover_v6_table(ocr,image_path=image_path,image_sha256=image_sha256)
        if v6:return v6,reasons
        annual,annual_notes=annual_grid_by_printed_ordinals(
            ocr,image_path=image_path,image_sha256=image_sha256)
        if annual:return annual,annual_notes
        advanced,anotes=advanced_table_rows(ocr,image_path=image_path,image_sha256=image_sha256)
        return (advanced,anotes) if advanced else ([],["OCR_REQUIRED_COLUMN_MISSING"])
    if len(groups["quantity"])!=1 or len(groups["amount"])>1:
        advanced,anotes=advanced_table_rows(ocr,image_path=image_path,image_sha256=image_sha256)
        return (advanced,anotes) if advanced else ([],["OCR_MULTIGROUP_HEADER_REQUIRES_REVIEW"])
    price_columns=groups["unit_price"]
    amount_only=not price_columns and len(groups["amount"])==1
    if amount_only:
        selected_unit_price=None
        composite_price=False
    elif len(price_columns)!=1:
        # Equipment/install/comprehensive-price sheets: select exactly the
        # explicitly printed 综合单价, not the first or last numeric value.
        comprehensive=[i for i in price_columns
                       if "综合单价" in columns[i]["token"]["text"]]
        if len(comprehensive)!=1:
            return [],["OCR_MULTIGROUP_HEADER_REQUIRES_REVIEW"]
        selected_unit_price=comprehensive[0]
        composite_price=True
    else:
        selected_unit_price=price_columns[0]
        composite_price=False

    def field_index(token):
        return min(range(len(columns)),key=lambda i:abs(columns[i]["x"]-token["x"]))

    name_idx=groups["item_name"][0] if groups["item_name"] else None
    if len(groups["item_name"])>1:
        # A spanning `项目` grouping column may sit beside the actual
        # priced `名称` column (F3521). Prefer a uniquely printed specific
        # name label, not the left-most section/group cell.
        exact=[i for i in groups["item_name"]
               if columns[i]["token"]["text"] in ("名称", "产品名称", "设备名称", "材料名称")]
        if len(exact)==1:
            name_idx=exact[0]
    unit_idx=groups["unit"][0] if groups["unit"] else None
    qty_idx=groups["quantity"][0]
    price_idx=selected_unit_price
    amount_idx=groups["amount"][0] if groups["amount"] else None
    spec_idx=groups["spec"][0] if groups["spec"] else None
    brand_idx=groups["brand"][0] if groups["brand"] else None
    header_floor=max(t["y1"] for t in header_toks)
    heading_indices={tok["i"] for tok in header_toks}
    # Printed table data can begin immediately below a two-line header;
    # never drop the first row merely because its box starts near header foot.
    below=[tok for tok in raw if tok["i"] not in heading_indices and
           tok["y0"]>header_floor-max(6,mh*.35)]
    # OCR sometimes shifts the printed 数量/单位 headings horizontally
    # relative to the actual grid. Correct ONLY when repeated data columns
    # show the pair inversely and unambiguously, with explicit OCR evidence.
    qty_unit_position_corrected=False
    if unit_idx is not None and abs(columns[qty_idx]["x"]-columns[unit_idx]["x"])>=25:
        def closest_col(tok):
            return min(range(len(columns)),key=lambda i:abs(columns[i]["x"]-tok["x"]))
        unit_in_qty=sum(closest_col(t)==qty_idx and bool(UNIT_RE.fullmatch(t["text"]))
                        for t in below)
        qty_in_unit=sum(closest_col(t)==unit_idx and number(t["text"]) is not None
                        for t in below)
        unit_in_unit=sum(closest_col(t)==unit_idx and bool(UNIT_RE.fullmatch(t["text"]))
                         for t in below)
        qty_in_qty=sum(closest_col(t)==qty_idx and number(t["text"]) is not None
                        for t in below)
        if (unit_in_qty>=3 and qty_in_unit>=3 and
            unit_in_unit<=1 and qty_in_qty<=1):
            columns[qty_idx]["x"],columns[unit_idx]["x"]=(
                columns[unit_idx]["x"],columns[qty_idx]["x"])
            qty_unit_position_corrected=True
    # Quantity/price numerics establish a true row; surrounding text may wrap.
    def parse_quantity_token(tok):
        if number(tok) is not None:
            return tok, None
        if implicit_unit=="QUANTITY_TOKEN_KG":
            match=re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(KG|公斤)\s*",tok,re.I)
            if match:return match.group(1),"kg"
        if implicit_unit=="QUANTITY_TOKEN_ENUMERATED":
            match=re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([^\d\s.]+)\s*",tok,re.I)
            if match and UNIT_RE.fullmatch(match.group(2)):
                return match.group(1),match.group(2)
        return None,None
    anchors=sorted([t for t in below
                    if field_index(t)==qty_idx and parse_quantity_token(t["text"])[0] is not None
                    and abs(t["x"]-columns[qty_idx]["x"])<=65],
                   key=lambda t:t["y"])
    # In some bounded direct-cost schedules the itemized priced section
    # explicitly ENDS at a printed `直接费小计`; later tax/management formulas
    # are not products. Require distinctive table-header evidence before
    # applying this section break (ordinary mid-table 小计 remains untouched).
    direct_cost_terminators=[t["y0"] for t in below if t["text"]=="直接费小计"]
    heading_text={t["text"] for t in header_toks}
    if (len(direct_cost_terminators)==1 and
            {"项目名称","数量","单价","合价"}.issubset(heading_text)):
        cutoff=direct_cost_terminators[0]
        anchors=[t for t in anchors if t["y0"]<cutoff]
    if not anchors:return [],["OCR_NO_NUMERIC_QUANTITY_ROWS"]

    # Exclude later summary/tax/overhead rows from the final priced item.
    # A printed summary row is a hard row boundary, not another item field.
    summary_boundaries=sorted(t["y0"] for t in below
             if t["text"] in ("小计","以上小计","直接费小计","总价","总计","合计","税费",
                               "公司运营管理费","管理费","硬件合计","施工合计",
                               "优惠金额","优惠后总计","税费(元)","合计(元)")
             or re.fullmatch(r"(?:以上)?小计\s*\(元\)|(?:总价|总计|管理费|税费|合计)\s*\(元\)",t["text"]))
    # A multi-line item cell can BEGIN before its own quantity/price row.
    # For widely spaced consecutive priced rows, use a uniquely visible
    # inter-item whitespace gap only when both rows have explicit printed
    # serial numbers in the left-most index column. This is *not* permission
    # to infer any numeric field or repair a stamped price from arithmetic.
    name_row_edges={}
    if name_idx is not None and len(anchors)>1:
        left_edge=columns[name_idx]["x"]-max(45,mh*2)
        serials=[t for t in below if t["x1"]<left_edge and
                 re.fullmatch(r"\d+(?:\.\d+)*",t["text"])]
        name_tokens=[t for t in below if field_index(t)==name_idx and
                     number(t["text"]) is None]
        for k,(a,b) in enumerate(zip(anchors,anchors[1:])):
            if b["y"]-a["y"]<max(78,mh*3.7):continue
            if not (any(abs(t["y"]-a["y"])<mh*.75 for t in serials) and
                    any(abs(t["y"]-b["y"])<mh*.75 for t in serials)):
                continue
            relevant=sorted([t for t in name_tokens
                if a["y"]-mh<=t["y"]<=b["y"]+mh],key=lambda v:v["y"])
            gaps=[(v["y0"]-u["y1"],(u["y1"]+v["y0"])/2)
                  for u,v in zip(relevant,relevant[1:])
                  if a["y"]+mh*.7< (u["y1"]+v["y0"])/2 <b["y"]-mh*.7]
            if gaps:
                strength,edge=max(gaps)
                if strength>=max(3,mh*.12) and edge<(a["y"]+b["y"])/2:
                    name_row_edges[k]=edge
    emitted=[];reviews=[]
    for j,q_anchor in enumerate(anchors):
        cy=q_anchor["y"]
        # Default midpoint bands avoid bleeding from next row.  A narrow,
        # amount-only repair table explicitly headed 维修项目 uses multi-line
        # equipment identifiers extending almost until the next priced row.
        long_repair_name=(amount_only and name_idx is not None and
                          columns[name_idx]["token"]["text"]=="维修项目")
        if long_repair_name:
            before=(cy-max(12,mh*.5) if j else max(header_floor,cy-max(33,mh*1.25)))
            after=(anchors[j+1]["y"]-max(11,mh*.55)
                   if j+1<len(anchors) else cy+max(45,mh*4.6))
        else:
            before=(cy+anchors[j-1]["y"])/2 if j else max(header_floor,cy-max(39,mh*1.35))
            after=(cy+anchors[j+1]["y"])/2 if j+1<len(anchors) else cy+max(39,mh*1.35)
        if j in name_row_edges:
            after=min(after,name_row_edges[j])
        if j-1 in name_row_edges:
            before=min(before,name_row_edges[j-1])
        upcoming=[z for z in summary_boundaries if z>cy+max(14,mh*.6)]
        if upcoming:after=min(after,upcoming[0]-max(3,mh*.2))
        tokens=[t for t in below if before<=t["y"]<after]
        group_by_col={i:[] for i in range(len(columns))}
        for tok in tokens:group_by_col[field_index(tok)].append(tok)

        ignored_noise=[]
        recovered_compound_amount=None
        def cell(idx):
            if idx is None or not group_by_col[idx]:return None
            col_tokens=group_by_col[idx]
            if idx in (price_idx,amount_idx) and len(col_tokens)==1 and (
                col_tokens[0]["text"] in ("(元)","元","(RMB)","RMB")):
                ignored_noise.append(col_tokens[0]["i"])
                return None
            if idx in (qty_idx,price_idx,amount_idx) and len(col_tokens)>1:
                # Only numeric OCR tokens CENTERED in the actual printed
                # column are eligible; long remarks on the right may be
                # assigned to the last price column by nearest-column fallback.
                numeric=[t for t in col_tokens
                         if (number(t["text"]) is not None or
                             (idx==qty_idx and implicit_unit=="QUANTITY_TOKEN_ENUMERATED" and
                              parse_quantity_token(t["text"])[0] is not None))
                         and abs(t["x"]-columns[idx]["x"])<=max(30,mh*1.7)]
                if len(numeric)==1:
                    ignored_noise.extend(t["i"] for t in col_tokens if t is not numeric[0])
                    return numeric[0]["text"]
                return None
            if idx==name_idx and len(col_tokens)>1:
                # Serial number in a narrow column left of 项目货物描述
                # may be closest to the name header. Never concatenate a
                # clear printed row index into an otherwise textual item.
                text_items=[t for t in col_tokens if number(t["text"]) is None]
                serials=[t for t in col_tokens if number(t["text"]) is not None and
                         t["x1"] < columns[idx]["x"]-max(18,mh*.55)]
                if text_items and serials and len(serials)+len(text_items)==len(col_tokens):
                    ignored_noise.extend(t["i"] for t in serials)
                    col_tokens=text_items
            if idx==unit_idx and len(col_tokens)>1:
                unit_matches=[t for t in col_tokens if UNIT_RE.fullmatch(t["text"])]
                if len(unit_matches)==1:
                    ignored_noise.extend(t["i"] for t in col_tokens if t is not unit_matches[0])
                    return unit_matches[0]["text"]
            return " ".join(t["text"] for t in
                            sorted(col_tokens,key=lambda z:(z["y"],z["x"])))
        name,unit,qty,price,amount=cell(name_idx),cell(unit_idx),cell(qty_idx),cell(price_idx),cell(amount_idx)
        source_qty=qty
        # Some OCR engines merge a line-amount with the adjacent notes:
        # '5000安装+材料'. Split ONLY when the printed amount column position
        # and an independent numeric quantity*unit-price both confirm it.
        if amount_idx is not None and not amount and price and qty and (
                number(price) is not None and number(qty) is not None):
            for tok in tokens:
                compound=re.fullmatch(
                    r"([¥￥]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)([^\d].+)",
                    tok["text"])
                if (compound and abs(tok["x0"]-columns[amount_idx]["x"])<=max(42,mh*1.7)
                        and number(compound.group(1)) is not None
                        and number(qty)*number(price)==number(compound.group(1))):
                    amount=compound.group(1)
                    recovered_compound_amount=dict(ocr_box_index=tok["i"],
                      printed_ocr_token=tok["text"],numeric_prefix=amount,
                      suffix=compound.group(2))
                    break
        if item_from_heading:
            name=item_from_heading
        if implicit_unit in ("台","次"):
            unit=implicit_unit
        elif implicit_unit in ("QUANTITY_TOKEN_KG", "QUANTITY_TOKEN_ENUMERATED"):
            qty,unit=parse_quantity_token(qty or "")
        if name and (EXCLUDE_RE.search(name) or
                     re.fullmatch(r".{1,18}(?:合计|小计|总计)",name)):
            # A subtotal can contain valid quantity×rate arithmetic, but
            # is not a separate priced bill item; do not double-count it.
            continue
        # A cost breakdown may use currency 元 as its reporting unit; these
        # rows must remain OCR REVIEW_REQUIRED, never become price indicators.
        allowed_unit=(unit and (UNIT_RE.fullmatch(unit) or unit=="元"))
        if not name or not allowed_unit:
            reviews.append({"anchor_id":q_anchor["i"],"reason":"OCR_MISSING_ITEM_OR_UNIT",
                            "tokens":[t["i"] for t in tokens]})
            continue
        if not price and not (amount_only and amount):
            reviews.append({"anchor_id":q_anchor["i"],"reason":"OCR_NO_PRICE_CELL",
                            "tokens":[t["i"] for t in tokens]})
            continue
        cost_category_headers=("人工类别","材料类别","机械类别","人工费类别","材料费类别","机械费类别")
        row_category=[tok["text"] for tok in group_by_col.get(name_idx,[])
                      if tok["text"] in cost_category_headers]
        if row_category:
            cleaned=[tok for tok in group_by_col[name_idx] if tok["text"] not in cost_category_headers]
            name=" ".join(t["text"] for t in sorted(cleaned,key=lambda t:(t["y"],t["x"]))) or None
            if not name:
                reviews.append({"anchor_id":q_anchor["i"],"reason":"OCR_ONLY_GROUP_HEADING"})
                continue
        problems=["OCR_NEEDS_VISUAL_CELL_VALIDATION"]
        if qty_unit_position_corrected:
            problems.append("OCR_QUANTITY_UNIT_HEADER_POSITION_CORRECTED_BY_REPEATED_GRID")
        if implicit_unit:
            problems.append("OCR_UNIT_INFERRED_FROM_EXPLICIT_HEADER_OR_QUANTITY_TOKEN")
        if item_from_heading:
            problems.append("OCR_ITEM_FROM_SINGLE_COMPOUND_PRICE_HEADER")
        if implicit_unit=="QUANTITY_TOKEN_KG":
            problems.append("OCR_MONTHLY_QUANTITY_PER_KG_PRICE_BASIS_REQUIRES_CHECK")
        if composite_price:
            problems.append("OCR_COMPOSITE_UNIT_PRICE_CHECK_BASIS")
        if j in name_row_edges or j-1 in name_row_edges:
            problems.append("OCR_NAME_ROW_BOUNDARY_FROM_PRINTED_SERIAL_AND_SPATIAL_GAP")
        if amount_only:
            problems.append("OCR_AMOUNT_ONLY_HEADER_NO_SEPARATE_UNIT_PRICE")
        if unit=="元":
            problems.append("OCR_COST_COMPONENT_CURRENCY_UNIT_NOT_BIDDING_QUOTE")
        if ignored_noise:
            problems.append("OCR_IGNORED_STRAY_NON_NUMERIC_COLUMN_TOKENS")
        if recovered_compound_amount:
            problems.append("OCR_AMOUNT_NUMERIC_PREFIX_FROM_AMOUNT_PLUS_REMARKS_BOX")
        if any(idx is not None and len(group_by_col[idx])>1
               and not (len([t for t in group_by_col[idx] if number(t["text"]) is not None])==1)
               for idx in (qty_idx,price_idx,amount_idx)):
            problems.append("OCR_AMBIGUOUS_MULTIPLE_NUMERIC_TOKENS")
        if not qty or number(qty) is None:problems.append("INVALID_QUANTITY")
        if price and number(price) is None:problems.append("INVALID_UNIT_PRICE")
        if amount and number(amount) is None:problems.append("INVALID_AMOUNT")
        calc=arithmetic(qty,price,amount)
        if calc in ("MISMATCH","INVALID_NUMBER"):problems.append(calc)
        if calc=="MISMATCH" and all(number(v) is not None for v in (qty,price,amount)):
            # Stamp/crop loss frequently truncates the printed amount. Flag
            # the evidence, but never substitute the computed multiplication
            # for an independently legible source amount.
            expected=str((number(qty)*number(price)).normalize())
            actual=clean(amount).replace(",","").replace("￥","").replace("¥","")
            if actual.isdigit() and len(actual)>=2 and expected.startswith(actual):
                problems.append("OCR_AMOUNT_POSSIBLY_TRUNCATED_NO_AUTO_CORRECTION")
        if any(t["score"] is not None and t["score"]<.7 for t in tokens):
            problems.append("OCR_LOW_CONFIDENCE_TOKEN")
        evidence={"method":"PADDLE_OCR_SPATIAL_HEADER","source_type":"OCR",
                  "column_headers":[{"role":c["role"],"text":c["token"]["text"],
                                    "ocr_box_index":c["token"]["i"],
                                    "ocr_box_indices":c["token"].get(
                                        "header_source_indices",[c["token"]["i"]]),
                                    "center_x":c["x"]}
                                    for c in columns],
                  "row_tokens":[{"text":t["text"],"score":t["score"],"ocr_box_index":t["i"],
                                "bbox":[t["x0"],t["y0"],t["x1"],t["y1"]],
                                "bound_role":columns[field_index(t)]["role"]}
                                for t in sorted(tokens,key=lambda x:(x["y"],x["x"]))],
                  "image_path":str(image_path) if image_path else None,
                  "image_sha256":image_sha256,
                  "row_bbox":[min(t["x0"] for t in tokens),min(t["y0"] for t in tokens),
                              max(t["x1"] for t in tokens),max(t["y1"] for t in tokens)],
                  "binding_status":"REVIEW_REQUIRED","issues":problems,
                  "record_type":("COST_COMPONENT" if unit=="元" else
                                 "COMPOSITE_PRICE" if composite_price else
                                 "AMOUNT_ONLY" if amount_only else "PRICE_DETAIL"),
                  "group_heading":row_category or None,
                  "price_components":(
                     [{"header":columns[k]["token"]["text"],"value":cell(k)}
                      for k in price_columns if k!=price_idx]
                      if composite_price else []),
                  "price_basis":(columns[price_idx]["token"]["text"] if price_idx is not None
                                 else columns[amount_idx]["token"]["text"]),
                  "unit_binding_basis":(columns[qty_idx]["token"]["text"] if implicit_unit
                                        else columns[unit_idx]["token"]["text"]),
                  "item_binding_basis":(columns[price_idx]["token"]["text"] if item_from_heading
                                        else columns[name_idx]["token"]["text"]),
                  "ignored_stray_ocr_box_indices":sorted(set(ignored_noise)),
                  "compound_amount_evidence":recovered_compound_amount,
                  "qty_unit_grid_realignment":qty_unit_position_corrected,
                  "source_quantity_token":source_qty,
                  "context_implicit_unit":implicit_unit,
                  "context_item_from_heading":item_from_heading,
                  "visual_verified":False,"field_binding_verified":False}
        emitted.append({"row_index":j+1,"group_index":0,"item_name":name,
                        "project_feature":cell(spec_idx),"unit":unit,"quantity":qty,
                        "unit_price":price,"amount":amount,"brand":cell(brand_idx),
                        "arithmetic_status":calc,"binding_status":"REVIEW_REQUIRED",
                        "evidence":evidence})
    if not emitted and not reviews:reviews.append("OCR_NO_PRICE_ROWS_AFTER_HEADER")
    return emitted,reviews

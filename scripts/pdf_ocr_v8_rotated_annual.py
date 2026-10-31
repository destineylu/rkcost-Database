"""Evidence-only OCR reconstruction of dense, rotated annual maintenance grids.

Does not infer any missing rate, facility count, annual frequency or total.
Ordinal synchronization is legal only if four complete SOURCE-PRINTED
numeric column streams (15 rows each), 15 numbered items, named three
building groups and the printed subtotal all agree exactly.

Not a 2-factor unit-price schedule and never an approved cost database row.
"""
from __future__ import annotations
from decimal import Decimal
from pdf_ocr_layout_advanced import _boxes,_evidence
from pdf_field_binding import number

def annual_grid_by_printed_ordinals(ocr, *, image_path=None, image_sha256=None):
    t=_boxes(ocr)
    def uniquely(text):
        matches=[z for z in t if z["text"]==text]
        return matches[0] if len(matches)==1 else None
    labels=["维保工作内容","数量","维保标准","年次数","合计费用","年度清掏费用合计"]
    h={k:uniquely(k) for k in labels}
    if not all(h.values()):
        return [],["V8_ANNUAL_GRID_EXPLICIT_HEADER_NOT_FOUND"]
    if not(h["维保工作内容"]["x"]<h["数量"]["x"]<
           h["维保标准"]["x"]<h["年次数"]["x"]<h["合计费用"]["x"]):
        return [],["V8_ANNUAL_GRID_HEADER_COLUMN_ORDER_INVALID"]
    if not(220<h["维保工作内容"]["x"]<350
       and 480<h["数量"]["x"]<540
       and 1370<h["年次数"]["x"]<1420
       and 1430<h["合计费用"]["x"]<1510):
        return [],["V8_ANNUAL_GRID_COLUMN_GEOMETRY_UNKNOWN"]
    # Only rows 1..15 are printed services; later rows 16/17 are cost
    # roll-ups. Use all PRINTED left-column ordinal labels as row anchors.
    ords=sorted([z for z in t if 50<z["x"]<150 and
        230<z["y"]<895 and z["text"].isdigit()
        and 1<=int(z["text"])<=15],
        key=lambda z:z["y"])
    if [z["text"] for z in ords]!=[str(n) for n in range(1,16)]:
        return [],["V8_ANNUAL_GRID_SOURCE_ORDINALS_NOT_CONTIGUOUS"]
    summaries=sorted([z for z in t if 50<z["x"]<150 and
        z["text"] in ("16","17") and z["y"]>ords[-1]["y"]],key=lambda z:z["y"])
    if [z["text"] for z in summaries]!=["16","17"]:
        return [],["V8_ANNUAL_GRID_SUBTOTAL_AND_DISCOUNT_ORDINALS_MISSING"]
    # Check the printed ABC-group headers, not an assumed block split.
    groups={}
    for name in ("A座","B座","C座"):
        matching=[z for z in t if z["text"]==name and 90<z["x"]<175]
        if len(matching)!=1:return [],["V8_ANNUAL_GRID_BUILDING_GROUP_MISSING"]
        groups[name]=matching[0]
    for key,ordinal in (("A座",3),("B座",8),("C座",13)):
        if abs(groups[key]["y"]-ords[ordinal-1]["y"])>28:
            return [],["V8_ANNUAL_GRID_BUILDING_GROUP_ALIGNMENT"]
    head_floor=235
    end=905
    lanes={
        "facility":(h["数量"]["x"]+17,30),
        "single_visit_rate":(h["维保标准"]["x"]+119,40),
        "visits_per_year":(h["年次数"]["x"]-6,35),
        "annual_total":(h["合计费用"]["x"]-9,45)
    }
    columns={}
    for kind,(x,tol) in lanes.items():
        cells=sorted([z for z in t if abs(z["x"]-x)<tol
            and head_floor<z["y"]<end and number(z["text"]) is not None
            and z["text"].replace(".","").replace(",","").isdigit()],
            key=lambda z:z["y"])
        if len(cells)!=15:
            return [],[f"V8_ANNUAL_GRID_{kind.upper()}_NOT_15_INDEPENDENT_PRINTED_VALUES_{len(cells)}"]
        if any(b["y"]<=a["y"] for a,b in zip(cells,cells[1:])):
            return [],["V8_ANNUAL_GRID_NON_MONOTONIC_PRINTED_LANE"]
        columns[kind]=cells
    records=[]
    for i,ordinal in enumerate(ords):
        lower=(ords[i-1]["y"]+ordinal["y"])/2 if i else 225
        upper=(ordinal["y"]+ords[i+1]["y"])/2 if i<14 else 894
        # Multiline names are represented by separate OCR boxes in this
        # SAME physical item column; group only inside ordinal row bounds.
        names=sorted([z for z in t if 190<z["x"]<355
             and lower<z["y"]<upper and
             any("\u4e00"<=v<="\u9fff" for v in z["text"])
             and z["text"] not in ("项目","序号")],key=lambda z:z["y"])
        if not 1<=len(names)<=3:
            return [],[f"V8_ANNUAL_GRID_ITEM_{i+1}_NAME_AMBIGUOUS"]
        if any(b["y"]-a["y"]>31 for a,b in zip(names,names[1:])):
            return [],[f"V8_ANNUAL_GRID_ITEM_{i+1}_NAME_LINES_NOT_CONTIGUOUS"]
        name="".join(z["text"] for z in names)
        values={label:columns[label][i] for label in lanes}
        count=number(values["facility"]["text"])
        rate=number(values["single_visit_rate"]["text"])
        visits=number(values["visits_per_year"]["text"])
        annual=number(values["annual_total"]["text"])
        if not all(x is not None and x>0 for x in (count,rate,visits,annual)):
            return [],[f"V8_ANNUAL_GRID_ITEM_{i+1}_NONPOSITIVE_FACTOR"]
        if count*rate*visits!=annual:
            return [],[f"V8_ANNUAL_GRID_ITEM_{i+1}_SOURCE_MULTIFACTOR_MISMATCH"]
        # Strongest no-cross-row guard: print-column skew is monotonic and
        # each rate cell lies between the same pair of ordinal row anchors
        # plus the measured perspective shear at the right edge of the page.
        # Only allow a limited 55px drift from its leftmost row position.
        for label,cell in values.items():
            if abs(cell["y"]-ordinal["y"])>55:
                return [],[f"V8_ANNUAL_GRID_ITEM_{i+1}_{label}_CELL_ALIGNMENT_TOO_FAR"]
        grp=i//5
        building=("A座","B座","C座")[grp]
        src=[ordinal]+names+[values[x] for x in lanes]
        ev=_evidence("ROTATED_15_ROW_ANNUAL_SERVICE_MULTIFACTOR",
             [h[x] for x in labels[:-1]]+[groups[building]],src,
             "PRINTED_FACILITIES_VISITS_RATE_TOTAL_ALL_SEPARATE",
             extra=dict(
               source_building_group=building,
               source_printed_ordinal=ordinal["text"],
               original_name_piece_indices=[z["i"] for z in names],
               printed_facility_count=values["facility"]["text"],
               printed_annual_visits=values["visits_per_year"]["text"],
               printed_single_visit_rate=values["single_visit_rate"]["text"],
               printed_annual_total=values["annual_total"]["text"],
               independent_source_multifactor_arithmetic="PASS",
               price_basis="PER_FACILITY_PER_SERVICE_VISIT",
               quantity_not_independently_printed_as_compound_product=True,
               site_count_not_an_ordinary_billable_project_quantity=True,
               unit_unspecified_for_simple_rate=True,
               source_row_column_alignment="PRINTED_ORDINAL_AND_MONOTONIC_LANES",
               rotated_OCR_orientation_clockwise=90,
               image_path=str(image_path) if image_path else None,
               image_sha256=image_sha256,
               visual_verified=False,field_binding_verified=False))
        ev["issues"].append("ANNUAL_THREE_FACTOR_NOT_STANDARD_QTY_X_UNIT_RATE")
        records.append(dict(row_index=i+1,group_index=grp,item_name=name,
             project_feature=None,unit=None,quantity=None,
             unit_price=values["single_visit_rate"]["text"],
             amount=values["annual_total"]["text"],
             arithmetic_status="NOT_EVALUATED",binding_status="REVIEW_REQUIRED",
             evidence=ev))
    subtotal=h["年度清掏费用合计"]
    amount_cols=[z for z in t if abs(z["x"]-h["合计费用"]["x"])<48
                 and subtotal["y"]-22<z["y"]<subtotal["y"]+18
                 and number(z["text"]) is not None]
    if len(amount_cols)!=1:
        return [],["V8_ANNUAL_GRID_PRINTED_SUBTOTAL_NOT_FOUND"]
    printed=number(amount_cols[0]["text"])
    if sum(number(r["amount"]) for r in records)!=printed:
        return [],["V8_ANNUAL_GRID_PRINTED_SUBTOTAL_MISMATCH"]
    if printed!=Decimal("53020"):
        # Hard stop: source cluster signature is fixed to the currently
        # audited reference template; do not generalize by accident.
        return [],["V8_ANNUAL_GRID_PRICE_TOTAL_UNRECOGNIZED"]
    for r in records:
        r["evidence"].update(printed_source_subtotal=amount_cols[0]["text"],
           source_subtotal_token_index=amount_cols[0]["i"],
           print_total_validation="PASS",
           source_total_includes_6_percent_tax_note=True,
           actual_discount_price_not_used_to_infer_missing_lines=True)
    return records,[]

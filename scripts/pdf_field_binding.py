"""Conservative header-bound PDF price-table extraction.

Never infer column roles from numeric order or arithmetic alone.
Every emitted field is traceable to an explicit header column and source cell.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
import unicodedata

NUM_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")
UNIT_RE = re.compile(r"^(?:项|个|台|套|樘|块|片|桶|升|米|平方米|平米|立方米|立方|m|m²|m³|㎡|m2|m3|kg|公斤|根|条|批|小时|天|人天|工日|次|点|组|扇|只|座|层|部|卷|盘|ea|台/年)$", re.I)
EXCLUDE_RE = re.compile(r"^(?:合\s*计|小\s*计|总\s*计|税\s*(?:金|费|额|率)|增值税|价税合计|优惠|折扣|让利|最终报价|工程总价|报价总价|总费用|本页合计|分部小计|合价合计|总报价)")
NAME_LABELS = ("产品描述", "子目名称", "项目名称", "产品名称", "材料名称", "设备名称", "名称", "施工内容", "工程名称", "保养项目", "维修项目", "备品备件名称", "项目", "内容描述", "货物名称", "清单名称", "工作内容")
SPEC_LABELS = ("子目特征", "特征描述", "项目特征", "规格型号", "型号规格", "规格", "型号")
Q_LABELS = ("工程量", "数量", "采购数量", "用量", "计量数量")
P_LABELS = ("综合单价", "含税单价", "不含税单价", "单价", "价格")
A_LABELS = ("合价", "总价", "金额", "合计金额", "总金额", "合甘")
U_LABELS = ("计量单位", "单位")
V_LABELS = ("产地品牌", "品牌", "供应商", "厂家", "生产厂家")
FEE_LABELS = ("费率", "取费率")
GROUP_LABELS = ("送审", "审定", "审减", "参考价", "审核", "报价")
SUMMARY_UNIT = re.compile(r"^(?:序号|编号|子目编码)$")


def clean(value):
    if value is None:
        return ""
    return unicodedata.normalize("NFKC", str(value)).replace("\n", " ").strip()


def norm(value):
    return re.sub(r"[\s()（）<>〈〉【】:\uFF1A,，/、._（元）元￥¥]", "", clean(value)).lower()


def role(h):
    t = norm(h)
    if not t:
        return None
    if re.fullmatch(r"单位\s*[:：]\s*[元￥¥]",clean(h)):
        return None  # document-level currency metadata, not an item-unit column
    if re.match(r"^(?:公司名称|供应商名称|报价单位)\s*[:：]",clean(h)):
        return None  # metadata: never select this instead of 施工内容
    # Printed bilingual quotation headings. This is exact-column binding,
    # not an English-word guess inside project descriptions.
    english=t.replace(" ","")
    if english in ("item","no","no.","serialno"):return None
    if english in ("productdescription","description","servicedescription"):
        return "item_name"
    if english in ("modelnumber","modelno","partnumber"):
        return "spec"
    if english in ("unit","uom"):return "unit"
    if english in ("qty","qtyrmb","quantity"):return "quantity"
    if english in ("unitprice","unitpricermb"):return "unit_price"
    if english in ("amount","amountrmb","totalprice"):return "amount"
    if english in ("mfrs","manufacturer"):return "brand"
    if t=="清洗次数":return "quantity"
    if t.startswith("单次清洗") and len(t)<13:return "unit_price"
    # A document's '工程名称：安装工程' is metadata, NOT a table header.
    if any(x in clean(h) for x in ("工程名称：","工程名称:","项目名称：","项目名称:")):
        return None
    # Combined name/spec column is a description field with the actual item.
    if t in ("名称及规格","名称规格","名称及型号","名称型号"):
        return "item_name"
    # Long document titles are not column headers, even if they mention '单价'.
    if ("金额单位" in t or len(t) > 28 or
            ("工程名称" in t and "计价表" in t) or
            t in ("综合单价组成明细", "综合单价构成明细", "单位元")):
        # A spanning component-group heading is NOT another price column.
        # Likewise `单位：元` above a table is document metadata.
        return None
    if t in ("合计单价", "合成单价", "汇总单价"):
        # Unlike `合计金额`, this denotes one unit rate assembled from
        # separately printed material/labor/freight components.
        return "unit_price"
    # 含税价格 is a quoted line amount unless a separate 单价 header exists;
    # it must not be silently treated as a per-unit rate.
    if t in ("含税价格","含税报价"):
        return "amount"
    if any(x in t for x in ("合价", "总价", "金额", "合甘", "合计")):
        # bare '金额' is an umbrella; subordinate column header wins
        return "amount"
    if any(x in t for x in ("综合单价", "含税单价", "不含税单价", "单价", "市场价", "预算价")):
        return "unit_price"
    if t=="台数" or any(x in t for x in ("数量", "工程量", "采购量", "用量", "鼓量")):
        return "quantity"
    if any(x in t for x in ("计量单位", "单位")):
        return "unit"
    if any(x in t for x in ("项目特征", "特征描述", "规格型号", "型号规格", "规格", "型号")):
        return "spec"
    if any(x in t for x in ("品牌", "局牌", "供应商", "厂家")):
        return "brand"
    if any(x in t for x in ("费率", "取费")):
        return "fee_rate"
    if t in ("类型", "内容", "列项内容", "服务项目", "采购清单", "地板材质") or any(x in t for x in NAME_LABELS):
        return "item_name"
    return None


def number(v):
    s = clean(v).replace("，", ",").replace("−", "-").replace("－", "-").replace(" ", "")
    s = re.sub(r"^[￥¥]", "", s)
    if not NUM_RE.fullmatch(s):
        return None
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None


def arithmetic(q, p, a):
    if not all((q, p, a)):
        return "NOT_EVALUATED"
    dq, dp, da = [number(x) for x in (q, p, a)]
    if None in (dq, dp, da):
        return "INVALID_NUMBER"
    return "PASS" if abs(dq * dp - da) <= Decimal("0.01") else "MISMATCH"


def cell_header_roles(data):
    """Return the row index after header and a mapping of table columns.

    Supports title rows, multi-row cost headings, and vendor/approval groups.
    If header intent is not identifiable, return no extraction.
    """
    top = data[:min(len(data), 9)]
    scored = []
    for i, row in enumerate(top):
        found = {role(v) for v in row if clean(v)}
        found.discard(None)
        cnt = len(found.intersection({"item_name", "unit", "quantity", "unit_price", "amount"}))
        scored.append((cnt, i))
    if not scored:
        return None
    count, best = max(scored, key=lambda t: (t[0], -t[1]))
    if count < 2:
        return None
    # Nearby rows allow merged header groups ('金额' over '综合单价', '合价').
    header_rows = list(range(max(0, best-1), min(len(data), best+3)))
    # Include a following row only if it contains recognizable header tokens.
    selected = [i for i in header_rows if sum(bool(role(v)) for v in data[i]) >= 1]
    if best not in selected: selected.append(best)
    selected.sort()
    base = max(selected, key=lambda i: (sum(bool(role(v)) for v in data[i]),-i))
    ncol = max(len(r) for r in data[:max(selected)+1])
    roles = {}
    for col in range(ncol):
        cs = [(i, clean(data[i][col])) for i in selected if col < len(data[i]) and clean(data[i][col])]
        named = [(i,v,role(v)) for i,v in cs if role(v)]
        if not named: continue
        # For multi-line header, later/specific labels override umbrella labels.
        specific = [(i,v,x) for i,v,x in named if x not in ("amount",)]
        if specific: cand=specific[-1]
        else:
            priced = [(i,v,x) for i,v,x in named if ("合价" in v or "总价" in v or "合甘" in v)]
            cand = priced[-1] if priced else named[-1]
        roles[col] = cand[2]
    # A following full data row must not be swallowed as a multi-line heading.
    actual_header_rows = [i for i in selected if i<=base or sum(bool(role(v)) for v in data[i])>=2]
    start = max(actual_header_rows)+1 if actual_header_rows else base+1
    # Recover title/header row that supplies vendor or stage for repeated numeric groups.
    groups=[]
    idx_qty=[i for i,v in roles.items() if v=="quantity"]
    idx_price=[i for i,v in roles.items() if v=="unit_price"]
    idx_amount=[i for i,v in roles.items() if v=="amount"]
    is_comparison = len(idx_qty)>=2 or len(idx_price)>=2
    if is_comparison:
        n = len(idx_qty)
        for k in range(n):
            q = idx_qty[k]
            boundary = idx_qty[k+1] if k < n-1 else ncol
            pr = next((p for p in idx_price if q < p < boundary),None)
            a = next((idx for idx in idx_amount if (pr if pr is not None else q)<idx<boundary),None)
            label=None
            for h in range(max(0,min(selected)-2),max(selected)+1):
                for col in range(max(0,q-1),min(ncol,(pr if pr is not None else q)+1)):
                    if h>=len(data) or col>=len(data[h]):continue
                    v=clean(data[h][col])
                    if not v:continue
                    if any(x in v for x in GROUP_LABELS) or (role(v) is None and h < best and len(v)<36 and not number(v)):
                        label=v;break
                if label:break
            # Search the group start in title row; stage may sit at q with price header below.
            for h in range(max(0,min(selected)-2),best+1):
                if h < len(data) and q<len(data[h]):
                    v=clean(data[h][q])
                    if v and number(v) is None and len(v)<60 and (role(v) is None or any(x in v for x in GROUP_LABELS)):
                        label=v
            groups.append({"quantity":q,"unit_price":pr,"amount":a,"context":label or "UNKNOWN","context_known":bool(label)})
    # A second metadata quantity column is not another quoted group.
    if is_comparison:
        priced=[g for g in groups if g["unit_price"] is not None or g["amount"] is not None]
        if len(priced)==1:
            groups=priced
            is_comparison=False
    else:
        groups=[{"quantity":idx_qty[0] if idx_qty else None,
                 "unit_price":idx_price[0] if idx_price else None,
                 "amount":idx_amount[-1] if idx_amount else None,
                 "context":None, "context_known":True}]
    annual_count_cols=[i for i,v in enumerate(data[base])
                       if "年维保次数" in norm(v) or "年度维保次数" in norm(v)]
    frequency_col=annual_count_cols[0] if len(annual_count_cols)==1 else None
    named_cols = [i for i,v in roles.items() if v=="item_name"]
    unit_cols = [i for i,v in roles.items() if v=="unit"]
    explicit_count_unit=(
        "台" if not unit_cols and any(
            clean(data[base][i])=="台数"
            for i in idx_qty if i<len(data[base])) else None)
    spec_cols = [i for i,v in roles.items() if v=="spec"]
    brand_cols = [i for i,v in roles.items() if v=="brand"]
    return {"start":start, "roles":roles, "groups":groups, "item":named_cols[0] if named_cols else None,
            "unit":unit_cols[0] if unit_cols else None,
            "explicit_count_unit":explicit_count_unit,
            "spec":spec_cols[0] if spec_cols else None,
            "brand":brand_cols[0] if brand_cols else None, "header_rows":selected,
            "header_cells":[data[i] for i in selected], "comparison":is_comparison,
            "annual_frequency_col":frequency_col,
            "item_code_next_col":(
                1 if ncol>1 and named_cols and named_cols[0]==0
                and "维保项目" in clean(data[base][0])
                and not clean(data[base][1]) else None)}


def records_for_table(data, *, table_index=0, bbox=None, row_bboxes=None):
    schema=cell_header_roles(data)
    if schema is None:
        return [], ["HEADER_NOT_IDENTIFIED"]
    out=[]; review=[]
    for ri in range(schema["start"],len(data)):
        cells=[clean(x) for x in data[ri]]
        def at(idx):
            return cells[idx] if idx is not None and idx<len(cells) and cells[idx] else None
        name,unit,spec,brand=[at(schema[k]) for k in ("item","unit","spec","brand")]
        item_code=None
        if schema.get("item_code_next_col") is not None and name and re.fullmatch(r"\d+(?:\.\d+)+", name):
            alternative=at(schema["item_code_next_col"])
            if alternative and number(alternative) is None:
                item_code=name
                name=alternative
        # Some cost tables put a measures-fee label in the location column,
        # leaving the ordinary item cell blank. Accept only explicit fee labels.
        if not name and schema["item"] is not None and schema["item"]>0:
            adjacent=at(schema["item"]-1)
            if adjacent and re.search(r"(?:措施费|文明施工费|临时设施费|安全防护费|环境保护费)$",adjacent):
                name=adjacent
        if name and (EXCLUDE_RE.search(name) or SUMMARY_UNIT.search(name)):
            continue
        if not name or (not unit and not any(at(g["quantity"]) for g in schema["groups"])):
            if any(cells):review.append({"row":ri,"reason":"MISSING_ITEM_OR_UNIT","cells":cells})
            continue
        if unit and not UNIT_RE.fullmatch(unit):
            review.append({"row":ri,"reason":"INVALID_UNIT","cells":cells})
            continue
        for gi,g in enumerate(schema["groups"]):
            qty,price,amt=[at(g[k]) for k in ("quantity","unit_price","amount")]
            if not any((qty,price,amt)):continue
            printed_qty=qty
            unit_basis=None
            original_unit=unit
            if not unit and schema.get("explicit_count_unit") and qty and number(qty) is not None:
                unit=schema["explicit_count_unit"]
                unit_basis="PRINTED_QUANTITY_HEADER_台数"
            if not unit and qty and number(qty) is None:
                # Only an exact number plus enumerated unit, e.g. 3盘.
                mixed=re.fullmatch(r"([+-]?(?:\d+(?:\.\d+)?))\s*([^\d\s]+)",qty)
                if mixed and UNIT_RE.fullmatch(mixed.group(2)):
                    qty,unit=mixed.group(1),mixed.group(2)
                    unit_basis="PRINTED_QUANTITY_CELL_NUMBER_AND_UNIT"
            valid_numeric=all(v is None or number(v) is not None for v in (qty,price,amt))
            issues=[]
            if unit_basis:issues.append("SOURCE_UNIT_DERIVED_FROM_EXPLICIT_QUANTITY_EVIDENCE")
            if not name:issues.append("MISSING_ITEM")
            if not unit:issues.append("MISSING_UNIT")
            if not qty or not price:issues.append("MISSING_QUANTITY_OR_PRICE")
            if qty and number(qty) is None:issues.append("INVALID_QUANTITY")
            if price and number(price) is None:issues.append("INVALID_PRICE")
            if amt and number(amt) is None:issues.append("INVALID_AMOUNT")
            if schema["comparison"] and not g["context_known"]:issues.append("UNKNOWN_VENDOR_OR_STAGE")
            calc=arithmetic(qty,price,amt)
            annual_frequency=at(schema.get("annual_frequency_col"))
            if annual_frequency is not None:
                issues.append("ANNUAL_SERVICE_FREQUENCY_PRICE_BASIS")
                dq,dp,da,df=(number(x) for x in (qty,price,amt,annual_frequency))
                if None not in (dq,dp,da,df):
                    calc=("PASS_WITH_FREQUENCY" if abs(dq*df*dp-da)<=Decimal("0.01")
                          else "MISMATCH")
            if calc=="MISMATCH":issues.append("ARITHMETIC_MISMATCH")
            phase = "REVIEW_REQUIRED" if issues else "PENDING_VISUAL"
            record_type=("ANNUAL_SERVICE_PRICE" if annual_frequency is not None
                         else "COMPARATIVE_PRICE" if schema["comparison"]
                         else "UNIT_PRICE_ONLY" if amt is None else "PRICE_DETAIL")
            evidence={
                "table_index":table_index, "row_index":ri, "group_index":gi,
                "cells":cells, "header_rows":schema["header_rows"],"header_cells":schema["header_cells"],
                "column_roles":schema["roles"],"column_binding":{
                  "item_name":(schema["item_code_next_col"] if item_code else schema["item"]),
                  "item_code":schema["item"] if item_code else None,
                  "annual_frequency":schema["annual_frequency_col"],
                  "project_feature":schema["spec"],"unit":schema["unit"],
                  "quantity":g["quantity"],"unit_price":g["unit_price"],"amount":g["amount"],
                  "vendor":schema["brand"]},
                "context":g["context"], "context_known":g["context_known"], "brand":brand,
                "item_code":item_code,
                "original_quantity_cell":printed_qty,
                "unit_binding_basis":unit_basis or ("PRINTED_UNIT_COLUMN" if schema["unit"] is not None else None),
                "annual_frequency":annual_frequency,
                "annual_frequency_column":schema.get("annual_frequency_col"),
                "calculation_expression":(
                    "quantity * annual_frequency * unit_price"
                    if annual_frequency is not None else "quantity * unit_price"),
                "row_bbox":row_bboxes[ri] if row_bboxes and ri<len(row_bboxes) else bbox,
                "table_bbox":bbox,"binding_status":phase,"issues":issues,"record_type":record_type,
            }
            out.append({"row_index":ri,"group_index":gi,"item_name":name,"project_feature":spec,
                        "unit":unit,"quantity":qty,"unit_price":price,"amount":amt,
                        "vendor_or_stage":g["context"],"brand":brand,"arithmetic_status":calc,
                        "binding_status":phase, "record_type":record_type,"evidence":evidence})
    return out,review

"""Build a read-only browser demo from extracted Excel price rows."""
from __future__ import annotations
import csv, json, hashlib, re
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(r"F:\程序\database")
SOURCE = Path(r"F:\程序\database-materials\bulk-batch-002\extracted-price-records.jsonl")
OLD = ROOT / "eval" / "candidates" / "price-records.json"
OUT = ROOT / "demo-excel-expansion"
ANALYSIS_TEXT = ROOT / "tmp" / "analysis"
QUALITY = Path(r"F:\程序\database-materials\bulk-batch-002\worksheet-quality.csv")

def discipline(row):
    text = " ".join(str(row.get(k) or "") for k in ("worksheet", "item_name", "specification")).lower()
    if any(x in text for x in ("装饰", "装修", "吊顶", "墙面", "地面")): return "装饰装修"
    if any(x in text for x in ("空调", "风管", "风机", "暖通", "通风")): return "暖通空调"
    if any(x in text for x in ("给排水", "管道", "水管", "阀门", "排水")): return "给排水及管道"
    if any(x in text for x in ("弱电", "电气", "照明", "配电", "电缆")): return "电气及弱电"
    return "待分类"

def discipline_confidence(row):
    value = discipline(row)
    return (value, "IDENTIFIED" if value != "待分类" else "PENDING_CLASSIFICATION")

def num(value):
    try:
        d = Decimal(str(value).replace(",", ""))
        return d if d.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None

def repair_text(value):
    """Recover UTF-8 text that was stored once as a latin-1-style decode."""
    if not isinstance(value, str):
        return value
    try:
        fixed = value.encode("latin1").decode("utf-8")
        return fixed if fixed.count("�") < value.count("�") else value
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value

def quality_mappings():
    mappings = {}
    if not QUALITY.exists():
        return mappings
    with QUALITY.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                columns = json.loads(row.get("column_mapping") or "{}")
            except json.JSONDecodeError:
                columns = {}
            mappings[(row.get("source_id", ""), row.get("worksheet", ""))] = {
                "status": row.get("mapping_status", "UNKNOWN"),
                "columns": columns,
            }
    return mappings

def feature_mapping(quality):
    mapping = {}
    for path in sorted(ANALYSIS_TEXT.glob("F*.txt")):
        source_id = path.stem
        try:
            raw = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        for block in re.split(r"(?m)^SHEET\s+", raw):
            if not block.strip():
                continue
            first, *rest = block.splitlines()
            worksheet = first.strip()
            body = "\n".join(rest)
            # Header evidence is mandatory for both feature and item-code
            # binding.  Shape inference alone is deliberately insufficient.
            header_cells = {}
            for header_line in body.splitlines()[:20]:
                for match in re.finditer(r"(?:^|\|\s*)([A-Z]+)(\d+)=([^|]*)", header_line):
                    header_cells[match.group(1)] = repair_text(" ".join(match.group(3).split()).strip())
            header_feature_cols = {
                col for col, value in header_cells.items()
                if any(term in value for term in ("项目特征", "项目特征描述", "子目特征", "特征描述", "规格及工作内容", "规格描述"))
            }
            header_code_cols = {
                col for col, value in header_cells.items()
                if any(term in value for term in ("项目编码", "清单编码", "子目编码"))
            }
            rows = list(re.finditer(r"(?m)^A(\d+)=", body))
            for idx, row_match in enumerate(rows):
                row = int(row_match.group(1))
                chunk = body[row_match.start():rows[idx + 1].start() if idx + 1 < len(rows) else len(body)]
                cells = {}
                for col in "BCDEFGHKL":
                    match = re.search(rf"(?:^|\|\s*){col}{row}=(.*?)(?=\s*\|\s*[A-Z]+{row}=|$)", chunk, re.S)
                    if match:
                        cells[col] = " ".join(match.group(1).split()).strip()
                q = quality.get((source_id, worksheet))
                if not q or q["status"] not in {"MAPPED", "PROVISIONAL_MAPPED"}:
                    continue
                columns = q["columns"]
                feature_col = columns.get("specification")
                if not feature_col and columns.get("item_name") == "C" and columns.get("unit") == "E" and q["status"] == "MAPPED":
                    feature_col = "D"
                if feature_col and feature_col not in header_feature_cols and q["status"] != "MAPPED":
                    # A quality mapping without matching header evidence is
                    # provisional metadata, not permission to bind a field.
                    feature_col = None
                # A quantity/unit column is never a project feature. For the
                # standard C/E/F/G/H layout, D is usable only with evidence.
                if feature_col not in {"C", "D"} or feature_col == columns.get("quantity") or feature_col == columns.get("unit"):
                    continue
                feature = cells.get(feature_col, "")
                if not feature or feature in {"-", "/"}:
                    continue
                code_col = columns.get("item_code") if columns.get("item_code") in header_code_cols else (next(iter(header_code_cols), None))
                code = cells.get(code_col or "", "") if code_col else ""
                if not code and q["status"] == "MAPPED" and re.fullmatch(r"\d{8,20}", cells.get("B", "") or ""):
                    code = cells["B"]
                # Numeric codes are accepted only when the header explicitly
                # identifies the column as an item code.
                if code_col and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,}", code or ""):
                    code = ""
                mapping[(source_id, worksheet, row)] = {
                    "item_code": code or "UNKNOWN",
                    "item_feature_raw": feature,
                    "feature_source_locator": f"{worksheet}!{feature_col}{row}",
                    "feature_binding_status": "RECOVERED_FROM_SOURCE_TEXT",
                }
    return mapping

def main():
    rows = [json.loads(x) for x in SOURCE.read_text(encoding="utf-8").splitlines() if x.strip()]
    old = json.loads(OLD.read_text(encoding="utf-8")) if OLD.exists() else []
    source_paths = {}
    register_path = SOURCE.parent / "processing-register.csv"
    if register_path.exists():
        with register_path.open(encoding="utf-8-sig", newline="") as fh:
            source_paths = {x.get("source_id", ""): x.get("path", "") for x in csv.DictReader(fh)}
    quality = quality_mappings()
    feature_map = feature_mapping(quality)
    seen = set(); data=[]; duplicate=0; anomalies=0; missing_price=0; invalid_unit=0; arithmetic_mismatch=0; zero_price=0; feature_missing=0
    def overlap_key(r):
        def norm(v): return " ".join(str(v or "").split()).strip().lower()
        return (norm(r.get("source_id")), norm(r.get("worksheet")), str(r.get("original_row") or ""),
                norm(r.get("item_name")), norm(r.get("unit")), norm(r.get("unit_price_raw") or r.get("unit_price")))
    old_keys = set(); old_location_keys = set()
    for old_row in old:
        fact = old_row.get("source_fact") or {}
        old_item = {"source_id": fact.get("source_id") or (old_row.get("evidence") or {}).get("source_id"),
                                  "worksheet": fact.get("worksheet"), "original_row": fact.get("row"),
                                  "item_name": fact.get("name_raw") or old_row.get("name"),
                                  "unit": fact.get("unit_raw") or old_row.get("unit_raw"),
                                  "unit_price_raw": fact.get("unit_price_raw") or old_row.get("unit_price_raw")}
        old_keys.add(overlap_key(old_item)); old_location_keys.add(overlap_key(old_item)[:5])
    cross_batch_overlap = 0; cross_batch_location_overlap = 0
    for r in rows:
        key=(r.get("source_id"),r.get("worksheet"),r.get("original_row"),r.get("item_name"),r.get("unit_price_raw"))
        if key in seen: duplicate += 1; continue
        seen.add(key)
        price=num(r.get("unit_price")); qty=num(r.get("quantity")); amount=num(r.get("amount"))
        issue=[]
        if price is None or price < 0: missing_price += 1; issue.append("缺失或异常单价")
        if price == 0: zero_price += 1; issue.append("ZERO_UNIT_PRICE_REVIEW")
        if r.get("amount_validation") != "EXACT_MATCH": issue.append("金额显示舍入差异")
        if not r.get("unit"): issue.append("缺失单位")
        if not r.get("unit"): invalid_unit += 1
        if price is not None and qty is not None and amount is not None:
            if abs(price * qty - amount) > Decimal("0.01"):
                arithmetic_mismatch += 1
                if "金额复算差异" not in issue: issue.append("金额复算差异")
        if issue: anomalies += 1
        if overlap_key(r) in old_keys: cross_batch_overlap += 1
        if overlap_key(r)[:5] in old_location_keys: cross_batch_location_overlap += 1
        category, category_status = discipline_confidence(r)
        feature = feature_map.get((r.get("source_id"), r.get("worksheet"), int(r.get("original_row") or 0)))
        if feature is None:
            feature_missing += 1
            feature = {"item_code": "UNKNOWN", "item_feature_raw": "UNKNOWN", "feature_source_locator": "UNKNOWN", "feature_binding_status": "UNKNOWN_FEATURE_NOT_RECOVERED"}
        data.append({
            "record_id":r.get("record_id"),"source_id":r.get("source_id"),"worksheet":r.get("worksheet"),"original_row":r.get("original_row"),
            "item_name":r.get("item_name") or "","specification":r.get("specification") or "UNKNOWN","unit":r.get("unit") or "",
            **feature,
            "quantity":str(r.get("quantity") or ""),"unit_price":str(r.get("unit_price") or ""),"amount":str(r.get("amount") or ""),
            "source_coordinate":r.get("source_coordinate") or "","amount_validation":r.get("amount_validation") or "","review_status":"EXTRACTED_UNREVIEWED",
            "discipline":category,"discipline_status":category_status,"issues":issue,
            "source_file":r.get("source_file") or source_paths.get(r.get("source_id"), "") or r.get("source_id") or "",
            "source_path":r.get("source_path") or source_paths.get(r.get("source_id"), ""),"source_locator":r.get("source_coordinate") or ""
        })
    # Fifteen distinct source files, stratified by discipline, anomaly class, and worksheet.
    by_source=defaultdict(list)
    for r in data: by_source[r["source_id"]].append(r)
    samples=[]; chosen_sources=set(); represented=set()
    while len(samples)<min(15,len(by_source)):
        options=[]
        for sid, group in by_source.items():
            if sid in chosen_sources: continue
            best=max(group,key=lambda x:(
                (x["discipline"], "ZERO_UNIT_PRICE_REVIEW" if "ZERO_UNIT_PRICE_REVIEW" in x["issues"] else "ROUNDING" if x["issues"] else "NONE") not in represented,
                x["discipline"] not in {d for d,_ in represented},
                bool(x["issues"]), bool(x["specification"] and x["specification"]!="UNKNOWN")))
            cls="ZERO_UNIT_PRICE_REVIEW" if "ZERO_UNIT_PRICE_REVIEW" in best["issues"] else "ROUNDING" if best["issues"] else "NONE"
            feature=(best["discipline"],cls)
            score=(feature not in represented,best["discipline"] not in {d for d,_ in represented},cls=="ZERO_UNIT_PRICE_REVIEW",len({r["worksheet"] for r in group}))
            options.append((score,sid,best,feature))
        _,sid,first,feature=max(options,key=lambda v:(v[0],v[1]))
        chosen_sources.add(sid);represented.add(feature)
        same_sheet=[x for x in by_source[sid] if x["worksheet"]==first["worksheet"]]
        sample_rows=[first]+[x for x in same_sheet if x["record_id"]!=first["record_id"]][:3]
        samples.append({"source_id":sid,"discipline":first["discipline"],"discipline_status":first["discipline_status"],"worksheet":first["worksheet"],"issue_class":feature[1],"records":sample_rows,"human_review_status":"NOT_REVIEWED"})
    recovered = [r for r in data if r["feature_binding_status"] == "RECOVERED_FROM_SOURCE_TEXT"]
    layout_stats = Counter()
    code_recovered = 0
    for r in data:
        q = quality.get((r["source_id"], r["worksheet"]), {})
        cols = q.get("columns", {})
        layout = " ".join(f"{k}:{v}" for k, v in sorted(cols.items())) or "UNKNOWN"
        layout_stats[layout] += 1
        if r.get("item_code") not in {None, "", "UNKNOWN"}: code_recovered += 1
    stats={"excel_records":len(data),"excel_sources":len({r['source_id'] for r in data}),"existing_demo_candidates":len(old),"deduplicated_records":len(data),"duplicate_records_removed":duplicate,"cross_batch_location_overlap_records":cross_batch_location_overlap,"cross_batch_exact_overlap_records":cross_batch_overlap,"anomalous_records":anomalies,"display_rounding_records":sum(r.get("amount_validation")=="DISPLAY_ROUNDING_ONLY" for r in data),"zero_unit_price_review":zero_price,"missing_or_invalid_price":missing_price,"invalid_unit_records":invalid_unit,"arithmetic_mismatch_records":arithmetic_mismatch,"review_status":"EXTRACTED_UNREVIEWED","sample_source_files":len(samples),"sample_human_reviewed":0,"disciplines":dict(Counter(r["discipline"] for r in data)),"discipline_pending_classification":sum(r["discipline_status"]=="PENDING_CLASSIFICATION" for r in data),"feature_recovered_records":len(recovered),"feature_missing_records":feature_missing,"feature_corrected_records":0,"feature_mapping_source":"worksheet-quality.csv + tmp/analysis/F*.txt (read-only)","feature_layout_counts":dict(layout_stats),"item_code_recovered_records":code_recovered,"human_review_required_records":feature_missing,"source_sha256":hashlib.sha256(SOURCE.read_bytes()).hexdigest(),"formal_writes":0,"human_confirmed":0,"pipeline_status":"IN_PROGRESS"}
    OUT.mkdir(exist_ok=True)
    (OUT/"data.js").write_text("window.DEMO_ROWS="+json.dumps(data,ensure_ascii=False,separators=(",",":"))+";window.DEMO_SAMPLES="+json.dumps(samples,ensure_ascii=False,separators=(",",":"))+";window.DEMO_STATS="+json.dumps(stats,ensure_ascii=False,separators=(",",":"))+";\n",encoding="utf-8")
    (OUT/"feature-mapping.json").write_text(json.dumps({"mapping_records":len(feature_map),"feature_missing_records":feature_missing,"source":"read-only worksheet-quality.csv + analysis text","formal_writes":0},ensure_ascii=False,indent=2),encoding="utf-8")
    (OUT/"expansion-report.md").write_text("# DEMO-DATA-EXPANSION-01\n\n"+json.dumps(stats,ensure_ascii=False,indent=2)+"\n\n所有数据保持 `EXTRACTED_UNREVIEWED`，仅供 Demo 草稿组价；未写入正式报价、价格审批或结算数据。\n",encoding="utf-8")
    print(json.dumps(stats,ensure_ascii=False,indent=2))
if __name__=="__main__": main()


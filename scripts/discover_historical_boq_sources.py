"""Discover likely historical BOQ sources from the frozen inventory.

This is a read-only discovery projection. It never creates candidates, writes the
database, or changes the STEP 3.5 package. Spreadsheet inspection intentionally
reuses the source-preserving parsers used by ingestion.
"""
from __future__ import annotations

import argparse
import json
import zipfile
import re
from collections import Counter
from pathlib import Path
from typing import Any

from backend.ingestion.parsers.docx import parse_docx
from backend.ingestion.parsers.legacy import parse_xls
from backend.ingestion.parsers.workbook import parse_workbook
from backend.ingestion.storage import IngestionError


HEADER_TERMS = {
    "项目编码", "项目名称", "项目特征", "计量单位", "工程量", "综合单价", "单价",
    "合价", "小计", "合计", "报价", "预算", "清单", "结算",
}
SHEET_TERMS = ("清单", "计价", "报价", "预算", "结算", "分部分项", "工程量")
PRICE_TERMS = ("单价", "综合单价", "合价", "工程量", "项目编码", "项目名称")
BOQ_PATH_TERMS = ("清单", "计价", "报价", "预算", "结算", "造价", "合同")
TRADE_TERMS = ("装修", "装饰", "拆除", "通风", "空调", "电气", "机电")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _sheet_signal(sheet: dict[str, Any]) -> dict[str, Any]:
    values: list[str] = []
    for row in sheet.get("rows", [])[:80]:
        for cell in row.get("cells", {}).values():
            value = _text(cell.get("value"))
            if value:
                values.append(value)
    joined = " | ".join(values)
    headers = sorted({term for term in HEADER_TERMS if term in joined})
    sheet_name = _text(sheet.get("name"))
    name_hits = [term for term in SHEET_TERMS if term in sheet_name]
    price_hits = [term for term in PRICE_TERMS if term in joined]
    numeric_cells = sum(1 for row in sheet.get("rows", []) for cell in row.get("cells", {}).values()
                        if cell.get("kind") == "number")
    score = min(6, len(headers)) + min(3, len(name_hits)) + (1 if numeric_cells else 0)
    return {"name": sheet_name, "headers": headers, "sheet_name_hits": name_hits,
            "price_field_hits": price_hits, "numeric_cells": numeric_cells,
            "physical_rows": len(sheet.get("rows", [])), "signal_score": score,
            "role_candidate": sheet.get("role_candidate")}


def _parse_spreadsheet(path: Path, extension: str) -> dict[str, Any]:
    with path.open("rb") as stream:
        if extension in {".xlsx", ".xlsm"}:
            return parse_workbook(stream)
        return parse_xls(stream)


def _docx_signal(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        data = parse_docx(stream)
    tables = 0
    cells = 0
    text_parts: list[str] = []
    def walk(items: list[dict[str, Any]]) -> None:
        nonlocal tables, cells
        for item in items:
            if item.get("kind") == "table":
                tables += 1
                for row in item.get("rows", []):
                    cells += len(row.get("cells", []))
            if item.get("kind") == "paragraph":
                text_parts.append(_text(item.get("text")))
            walk(item.get("blocks", []))
    walk(data.get("body", []))
    joined = " | ".join(text_parts)
    hits = sorted({term for term in HEADER_TERMS if term in joined})
    return {"tables": tables, "table_cells": cells, "header_hits": hits,
            "state": data.get("state"), "warnings": data.get("warnings", [])}


def classify(record: dict[str, Any], root: Path) -> dict[str, Any]:
    path = root / record["path"]
    ext = record["extension"].lower()
    context = record["path"].replace("\\", "/")
    context_hits = sorted({term for term in BOQ_PATH_TERMS if term in context})
    trade_hits = sorted({term for term in TRADE_TERMS if term in context})
    result: dict[str, Any] = {
        "source_id": record["id"], "path": record["path"], "extension": ext,
        "bytes": record.get("bytes"), "sha256": record.get("sha256"),
        "project_directory_context": str(Path(record["path"]).parent).replace("\\", "/"),
        "possible_document_type": "unknown", "possible_price_data": False,
        "workbook_sheet_information": [], "processing_capability": "inventory_only",
        "priority": "low", "status": "uninspected", "reason": "",
        "path_signal_hits": context_hits, "trade_signal_hits": trade_hits,
    }
    if ext in {".xlsx", ".xlsm", ".xls"} and path.exists():
        try:
            parsed = _parse_spreadsheet(path, ext)
            sheets = [_sheet_signal(sheet) for sheet in parsed.get("sheets", [])]
            result["workbook_sheet_information"] = sheets
            strong = [sheet for sheet in sheets if sheet["signal_score"] >= 3 and
                       (sheet["price_field_hits"] or sheet["sheet_name_hits"])]
            result["possible_document_type"] = "priced_boq_workbook" if strong else "workbook_needing_judgement"
            result["possible_price_data"] = bool(strong)
            result["processing_capability"] = "A_direct_existing_workbook_parser" if strong else "B_parser_needs_manual_mapping"
            result["priority"] = "high" if strong and (trade_hits or context_hits) else "medium" if strong else "low"
            result["status"] = "candidate_source" if strong else "reviewed_non_boq_or_unclear"
            result["reason"] = ("工作表/表头同时出现清单字段和数量类数字，可直接进入现有解析观察；"
                                "仍需人工确认项目、价格阶段和合同归属。" if strong else
                                "已用现有工作簿解析器读取，但没有形成稳定的清单字段组合。")
            result["parser_state"] = parsed.get("state")
            result["parser_warnings"] = parsed.get("warnings", [])
        except (OSError, ValueError, TypeError, KeyError, IndexError, zipfile.BadZipFile, IngestionError) as exc:
            result.update({"processing_capability": "D_current_parser_failed", "status": "parse_failed",
                           "reason": f"现有解析器无法读取：{type(exc).__name__}"})
        return result
    if ext == ".docx" and path.exists():
        try:
            signal = _docx_signal(path)
            result["workbook_sheet_information"] = [{"docx": signal}]
            likely = signal["tables"] > 0 and (signal["header_hits"] or context_hits)
            result.update({"possible_document_type": "docx_boq_or_attachment" if likely else "docx_needs_judgement",
                           "possible_price_data": bool(likely),
                           "processing_capability": "B_docx_table_manual_judgement",
                           "priority": "medium" if likely else "low",
                           "status": "candidate_source" if likely else "reviewed_non_boq_or_unclear",
                           "reason": "存在表格及清单/价格词，需人工确认表格语义和价格口径。" if likely else
                           "DOCX已可解析，但未发现稳定的清单价格信号。"})
        except (OSError, ValueError, TypeError, KeyError, IndexError, zipfile.BadZipFile, IngestionError):
            result.update({"processing_capability": "D_current_parser_failed", "status": "parse_failed",
                           "reason": "DOCX现有解析器读取失败。"})
        return result
    if ext == ".pdf":
        low_text = int(record.get("low_text_pages") or 0)
        likely = bool(context_hits) or any(term in _text(record.get("text", "")) for term in HEADER_TERMS)
        result.update({"possible_document_type": "scanned_or_pdf_boq" if likely else "pdf_needs_judgement",
                       "possible_price_data": likely, "processing_capability": "C_ocr_or_pdf_manual_review",
                       "priority": "medium" if likely and low_text == 0 else "low",
                       "status": "candidate_source" if likely else "not_prioritized",
                       "reason": "路径/库存信号提示可能为价格清单；扫描或版式复杂资料留给后续OCR/人工。" if likely else
                       "PDF未出现足够的清单来源信号，暂不优先。"})
        return result
    result.update({"possible_document_type": "unsupported_or_non_price_document",
                   "processing_capability": "E_not_historical_price_priority", "status": "not_prioritized",
                   "reason": "当前格式/路径信号不支持将其列为历史价格清单优先来源。"})
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--inventory", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    root = args.root.resolve()
    inventory_path = (args.inventory or root / "docs/plans/evidence/inventory.json").resolve()
    out = (args.out or root / "docs/step-4-5a/historical-boq-source-register.json").resolve()
    records = json.loads(inventory_path.read_text(encoding="utf-8"))
    register = [classify(record, root) for record in records]
    payload = {"schema_version": "STEP-4.5A-source-register-v1", "inventory": str(inventory_path.relative_to(root)),
               "source_count": len(register), "records": register,
               "counts": {"extension": dict(sorted(Counter(r["extension"] for r in register).items())),
                          "processing_capability": dict(sorted(Counter(r["processing_capability"] for r in register).items())),
                          "possible_price_data": sum(bool(r["possible_price_data"]) for r in register)}}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload["counts"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""Evidence-limited PDF-page coverage, not corpus-wide completeness.

Only F0077 p3/p4/p6 have printed-source inventory reconciled row by row.
Any other PDF page receives UNKNOWN, rather than a fake 100% coverage badge.
"""
from __future__ import annotations
from collections import Counter
from functools import lru_cache
import json
import csv
from . import v9_queue_store as store

@lru_cache(maxsize=1)
def f0077_remaining_inventory():
    path=store.SOURCE/"f0077-remaining-pages-native-priced-reconciliation.json"
    if not path.is_file():return None
    data=json.loads(path.read_text("utf8"))
    if data.get("version")!="V9_SOURCE_NATIVE_ADDITIONAL_PAGE_01":
        return None
    return data

@lru_cache(maxsize=1)
def f0077_source_inventory():
    path=store.SOURCE/"f0077-native-missing-price-reconciliation.json"
    if not path.is_file():return None
    evidence=json.loads(path.read_text("utf8"))
    if evidence.get("version")!="V9_SOURCE_NATIVE_RECONCILIATION_01":
        return None
    return evidence

@lru_cache(maxsize=1)
def v10_native_image_inventory():
    path=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019/three-pdf-original-image-ocr-recovery-manifest.json"
    if not path.is_file():return None
    data=json.loads(path.read_text("utf8"))
    return data if data.get("version")=="V10_3_PDF_AUTOMATIC_IMAGE_OCR_CROSSCHECK_01" else None

@lru_cache(maxsize=1)
def v12_boq_machine_inventory():
    path=store.ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019/V12-900-NAME-UNIT-RECONCILIATION.csv"
    if not path.is_file():return {}
    grouped={}
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            key=(r["source_id"],int(r["source_pdf_page"]))
            g=grouped.setdefault(key,{"source_rows":0,"staging_eligible":0})
            g["source_rows"]+=1
            if (r["staging_ready_MACHINE_ONLY"]=="TRUE"
                and len(r["printed_item_code"])==12):
                g["staging_eligible"]+=1
    return grouped

def source_page_coverage(source_id,page,category,rows):
    if category!="recovered":
        return dict(audit_scope="AMOUNT_EXCEPTIONS_ONLY",
                    note="本表只列出已发现的金额异常，不代表原PDF本页全部工程明细",
                    source_priced=None,queued_count=len(rows),gap_count=None,
                    nonpriced=[],is_reconciled=False)
    # V12 source-OCR geometry matched rows are NOT a source-image printed
    # row census. Only 606/900 strongest proposals are currently in V9.
    vm=v12_boq_machine_inventory().get((source_id,page))
    if vm and any(x["original"].get("version") in
                  ("V12_BOQ_STRICT_OCR_SOURCE_ROW_PROPOSAL_01",
                   "V13_BOQ_OCRV5_OCRV6_ITEMCODE_UNIT_CORROBORATED_01")
                  for x in rows):
        return dict(audit_scope="V12_OCR_BILL_OF_QUANTITIES_NUMERIC_COLUMN_CANDIDATES",
             native_pattern_checked=True,source_priced=vm["source_rows"],
             queued_count=len(rows),gap_count=max(0,vm["source_rows"]-len(rows)),
             v12_held_OCR_only=max(0,vm["source_rows"]-len(rows)),
             nonpriced=[],is_reconciled=False,
             note="仅为OCR列位置、数量×综合单价≈合价筛出的机器候选范围，未入队项仍在V12待补证CSV。非原图逐行完整清点，不代表本页真实计价条目总数。")
    # Narrow native-text-row-pattern cohort only; do NOT call entire
    # PDF complete. All confirmed machine proposals are present, but
    # irregular multi-line/scanned rows can still be missing.
    if source_id in ("F0124","F1005","F1006"):
        manifest=v10_native_image_inventory()
        if manifest:
            source=[x for x in manifest["candidates"] if x["source_id"]==source_id
                    and x["source_pdf_page"]==page]
            unresolved=[x for x in manifest["unresolved"] if x["source_id"]==source_id
                        and int(x["page"])==page]
            expected=len(source)+len(unresolved)
            if expected:
                return dict(audit_scope="V10_NARROW_NATIVE_PRICE_LINE_PATTERN_ONLY",
                    native_pattern_checked=True,source_priced=expected,queued_count=len(rows),
                    gap_count=max(0,expected-len(rows)),nonpriced=[],is_reconciled=False,
                    held_source_ocr_crosscheck=len(unresolved),
                    note="仅指正则提取的原生PDF印刷量价行是否已入待审队列；尚未逐行清点所有非标准/扫描内容，不能宣称本页或整份PDF完整")
    inventory=f0077_source_inventory()
    if source_id=="F0077" and inventory and page in (3,4,6):
        src=[r for r in inventory["rows"] if r["page"]==page]
        paid=[r["ordinal"] for r in src if r["state"] in
              ("IN_V9_REVIEW_QUEUE","SOURCE_PRICE_MISSING_FROM_V9")]
        existing=[str(r["original"].get("printed_ordinal")) for r in rows]
        missing=sorted(set(paid)-set(existing),key=lambda x:tuple(map(int,x.split("."))))
        nonpriced=[r for r in src if r["state"]=="SOURCE_NON_PRICED_BY_CLIENT"]
        return dict(audit_scope="RECONCILED_ORIGINAL_PRINTED_PRICE_ROWS",
             source_priced=len(paid),queued_count=len(rows),
             gap_count=len(missing),missing_ordinals=missing,
             nonpriced=nonpriced,is_reconciled=True,
             note="逐行对照本页原印刷价格行、非本方计价行和来源字框；不代表其他来源PDF或全库完整")
    remaining=f0077_remaining_inventory()
    if source_id=="F0077" and remaining and page in (5,7,8,9):
        original=[r for r in remaining["rows"] if r["page"]==page]
        paid={r["ordinal"] for r in original if r["class_name"]=="PRICED_SOURCE_LINE"}
        queued={str(r["original"].get("printed_ordinal")) for r in rows}
        missing=sorted(paid-queued,key=lambda x:tuple(map(int,x.split("."))))
        adjustments=[r for r in remaining["source_adjustments"] if r["page"]==page]
        unparsed=[r for r in original if r["class_name"]=="UNPRICED_OR_UNPARSED_REVIEW"]
        return dict(audit_scope="RECONCILED_ORIGINAL_PRINTED_PRICE_ROWS",
            source_priced=len(paid),queued_count=len(rows),
            gap_count=len(missing),missing_ordinals=missing,
            nonpriced=[],adjustments=adjustments,source_unparsed=unparsed,
            is_reconciled=True,
            note="仅为该页已识别的普通计价行覆盖；额外原文序号需按非计价/待核单独说明，税费折扣不计入工程单价")
    return dict(audit_scope="SOURCE_PAGE_NOT_FULLY_RECONCILED",
                source_priced=None,queued_count=len(rows),gap_count=None,
                nonpriced=[],is_reconciled=False,
                note="当前仅有已确认候选，尚未独立完成原PDF全部计价行清点，不能宣称本页完整")

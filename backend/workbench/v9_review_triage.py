"""V9 machine-assisted triage without asserting human review.

A reproducible machine-only decision support layer for grouped source pages.
No statuses or official prices are modified here. Numeric arithmetic is only
a consistency check, NOT evidence of the correctness of printed fields.
"""
from __future__ import annotations
from collections import defaultdict
from decimal import Decimal
from . import v9_queue_store as store


def row_triage(item):
    data=item["current"]
    original=item["original"]
    qty,price,amount=(store.num(data.get(k,"")) for k in
                      ("quantity","unit_price","amount"))
    numeric=(None not in (qty,price,amount) and qty>0 and price>=0 and amount>=0
             and abs(qty*price-amount)<=Decimal(".01"))
    if item["category"]=="amount_anomaly":
        risk="EXCEPTION_MANUAL"
        summary="金额/错列/遮挡异常：须逐项核对，不允许随同页批量确认"
        evidence="HUMAN_IMAGE_CORRECTION_UNRESOLVED"
    else:
        native=bool(original.get("two_independent_text_layers_agree") or
                    original.get("independent_original_native_text_matched"))
        scanned=bool(original.get("original_scanned_image_not_machine_readable") or
                     original.get("item_name_visual_review_required") or
                     original.get("unit_visual_review_required"))
        if original.get("version")=="V13_BOQ_OCRV5_OCRV6_ITEMCODE_UNIT_CORROBORATED_01":
            risk="V13_DUAL_OCR_CODE_UNIT_MACHINE_PROVISIONAL"
            summary="V5/V6两模型12位清单编码一致，V6从原图补识别单位；金额仅V5单行计算自洽，仍待原图和合同口径核实"
            evidence="OCRV5_OCRV6_CODE_UNIT_SOURCE_IMAGE_SHA_ARITHMETIC"
        elif original.get("version")=="V12_BOQ_STRICT_OCR_SOURCE_ROW_PROPOSAL_01":
            risk="V12_BOC_OCR_SOURCE_ROW_PROVISIONAL"
            summary="零草稿页的清单列坐标、原图像素及OCR量价复算一致；名称和单位只来自OCR，未经人工/独立文字引擎确认"
            evidence="ORIGINAL_PDF_SHA_OCR_JPEG_SHA_NUMERIC_BOXES_NAME_COLUMN"
        elif original.get("version")=="V10_NATIVE_IMAGE_AND_SAVED_OCR_CROSSCHECK_01" and numeric:
            risk="SOURCE_IMAGE_OCR_CROSSCHECKED"
            summary="原PDF文字位置＋渲染图像数字像素＋既有OCR价格单元交叉对应；待人工复核项目/合同口径"
            evidence="NATIVE_RENDERED_PIXEL_AND_PREVIOUS_OCR_AMOUNT"
        elif original.get("version")=="V10_NATIVE_IMAGE_OCR_REVIEW_01":
            risk="SOURCE_NATIVE_OCR_HOLD"
            summary="原文计价行与印刷像素已定位，但OCR单价/合价未可靠对应，需原图复核"
            evidence="NATIVE_PDF_AND_PIXEL_OCR_UNVERIFIED"
        elif original.get("version") in ("V9_SOURCE_NATIVE_MISSING_PRICE_01",
                                       "V9_SOURCE_NATIVE_ADDITIONAL_PAGE_01") and numeric:
            risk="SOURCE_NATIVE_ADDENDUM"
            summary="原PDF单独文本及字框、金额复算一致；OCR未交叉复核，描述待确认"
            evidence="NATIVE_WORD_BOXES_ONLY"
        elif native and numeric and not scanned:
            risk="CROSS_TEXT_ARITHMETIC"
            summary="OCR与PDF文字交叉对应；数量×单价=合价（尚需合同口径）"
            evidence="NATIVE_TEXT_AND_OCR"
        elif numeric:
            risk="SCAN_NAME_UNIT"
            summary="数字算术一致；扫描件项目名称、单位仍需原图核对"
            evidence="OCR_ONLY_NEEDS_IMAGE_READING"
        else:
            risk="NUMERIC_REVIEW"
            summary="数量、单价、合价无法通过严格复算"
            evidence="ARITHMETIC_UNCONFIRMED"
    missing=[k for k in ("specification","tax_basis","supply_mode","price_stage")
             if not data.get(k)]
    if not data.get("unit"):missing.append("unit")
    if not data.get("item_name"):missing.append("item_name")
    return dict(risk=risk,summary=summary,arithmetic_checked=numeric,
                evidence=evidence,missing_context=missing,
                can_batch_context=item["category"]=="recovered" and
                                  item["state"] in ("PENDING","NEEDS_EVIDENCE"))

def ordinal_key(item):
    serial=str(item.get("original",{}).get("printed_ordinal") or "")
    parts=serial.split(".")
    if parts and all(p.isdecimal() for p in parts):
        return (0,tuple(int(p) for p in parts),item["key"])
    return (1,(0,),item["key"])

def grouped(rows):
    index=defaultdict(list)
    for row in rows:
        index[(row["source_id"],row["page"],row["source_sha"],row["category"])].append(row)
    result=[]
    # Put the six page-wide recovery reviews before the high-risk exceptions.
    for (sid,page,sha,category),items in sorted(index.items(),
                          key=lambda pair:(pair[0][3]!="recovered",pair[0][0],pair[0][1])):
        items=sorted(items,key=ordinal_key)
        risk=[row_triage(x) for x in items]
        result.append(dict(source_id=sid,page=page,sha=sha,category=category,
            rows=items,row_count=len(items),
            numerical_consistency=sum(x["arithmetic_checked"] for x in risk),
            verified_two_text=sum(x["risk"]=="CROSS_TEXT_ARITHMETIC" for x in risk),
            needs_scan_name_unit=sum(x["risk"]=="SCAN_NAME_UNIT" for x in risk),
            native_addenda=sum(x["risk"]=="SOURCE_NATIVE_ADDENDUM" for x in risk),
            image_ocr_confirmed=sum(x["risk"]=="SOURCE_IMAGE_OCR_CROSSCHECKED" for x in risk),
            image_ocr_unconfirmed=sum(x["risk"]=="SOURCE_NATIVE_OCR_HOLD" for x in risk),
            v12_machine_provisional=sum(x["risk"]=="V12_BOC_OCR_SOURCE_ROW_PROVISIONAL" for x in risk),
            v13_dual_ocr_provisional=sum(x["risk"]=="V13_DUAL_OCR_CODE_UNIT_MACHINE_PROVISIONAL" for x in risk),
            needs_exception=sum(x["risk"]=="EXCEPTION_MANUAL" for x in risk),
            states={k:sum(x["state"]==k for x in items) for k in store.STATES}))
    return result

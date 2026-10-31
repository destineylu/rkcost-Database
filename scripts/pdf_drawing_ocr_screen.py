"""Conservative, source-evidenced pre-OCR screening for price-irrelevant CAD drawing pages.

This module never approves price rows. If evidence is insufficient, KEEP_OCR.
No trained ML or VLM is available here, so "intelligent" means transparent
multi-signal source triage with a fail-open route back to OCR.
"""
from __future__ import annotations
import re
from pathlib import Path
from dataclasses import dataclass,asdict
import pymupdf

# Use the PDF's *basename*, not its parent directory. Quote and drawing files
# routinely coexist inside a directory named '合同', '图纸', etc.
DRAWING_TITLE = re.compile(
    r"(?:平面(?:布置)?图|立面图|剖面图|节点(?:详)?图|构造详图|大样图|"
    r"施工图|配筋图|布线图|布置图|系统图|电气图|接线图|"
    r"轴测图|结构图|示意图|设备安装图|尺寸图|详图|图纸|"
    r"设计总说明|结构设计说明|总平面图|天花图|竣工图)",
    re.I,
)
# A title that describes any cost/price listing must not be skipped, even when
# it also contains drawing-like tokens (e.g. a quotation's drawing appendix).
PRICE_FILENAME = re.compile(
    r"(?:报价|预算|结算|决算|工程量|采购清单|计价|造价|"
    r"单价|价格|清单|合同价|投标|询价|材料表|设备表|工程签证|"
    r"费用|价目|金额|付款|对账|价格表|费用表|发票|"
    r"quotation|bill of quantities|price|invoice|BOQ|cost|estimate)",
    re.I,
)
PRICE_PAGE = re.compile(
    r"(?:综合单价|单价|金额|合价|含税价|合同价|人民币|小计|报价|"
    r"工程量清单|计量计价|材料费|人工费|机械费|"
    r"unit\s*price|amount\s*\(?rmb|total\s*price|quotation|"
    r"subtotal|bill\s+of\s+quantities|[¥￥]|\bRMB\b|元[/／]?[㎡m²]?)",
    re.I,
)
TITLE_BLOCK = re.compile(
    r"(?:PROJECT\s+MANAGER|DESIGNED\s+BY|DRAWN\s+BY|"
    r"CHECKED\s+BY|APPROVED\s+BY|REVISION\s+RECORD|"
    r"NOT\s+VALID\s+FOR\s+CONSTRUCTION|"
    r"施工图|设计单位|图号|专业负责人)",
    re.I,
)

@dataclass(frozen=True)
class DrawingScreen:
    decision: str
    reason: str
    document_filename: str
    native_text_chars: int
    drawing_vectors: int
    page_width: float
    page_height: float
    titleblock_found: bool
    price_signal_found: bool
    classifier_version: str="drawing-preocr-01"

def classify_page(filename: str, page: pymupdf.Page) -> DrawingScreen:
    """No OCR/rendering/network; conservative visual-structure metadata."""
    title=Path(filename).name
    rect=page.rect
    def pack(decision,reason,text="",vectors=0,tblock=False,price=False):
        return DrawingScreen(decision,reason,title,len(text),vectors,
                             round(rect.width,1),round(rect.height,1),
                             bool(tblock),bool(price))
    if PRICE_FILENAME.search(title):
        return pack("KEEP_OCR","PRICE_OR_BOQ_FILENAME")
    if not DRAWING_TITLE.search(title):
        return pack("KEEP_OCR","NO_EXPLICIT_DRAWING_TITLE")
    try:
        text=page.get_text("text",sort=False)
    except Exception:
        return pack("KEEP_OCR","NATIVE_TEXT_READ_FAILED")
    if PRICE_PAGE.search(text):
        return pack("KEEP_OCR","PAGE_CONTAINS_PRICE_OR_BOQ_LANGUAGE",
                    text,price=True)
    tblock=bool(TITLE_BLOCK.search(text))
    if not tblock:
        # Scanned drawings and PDF pages missing a titleblock remain eligible
        # for full OCR. Avoid guessing from filename alone.
        return pack("KEEP_OCR","NO_NATIVE_TITLE_BLOCK",text)
    try:
        # get_cdrawings uses an efficient compact representation.
        vector_count=len(page.get_cdrawings())
    except Exception:
        return pack("KEEP_OCR","VECTOR_GEOMETRY_READ_FAILED",text,tblock=tblock)
    if vector_count<150:
        return pack("KEEP_OCR","INSUFFICIENT_DRAWING_VECTOR_EVIDENCE",text,
                    vector_count,tblock)
    # A price table may be rasterized into an otherwise vector-heavy drawing.
    try:
        image_blocks=[b for b in page.get_text("dict")["blocks"] if b["type"]==1]
        page_area=max(1.0,rect.width*rect.height)
        if any((b["bbox"][2]-b["bbox"][0])*(b["bbox"][3]-b["bbox"][1])/page_area>0.20
               for b in image_blocks):
            return pack("KEEP_OCR","LARGE_EMBEDDED_RASTER_MAY_CONTAIN_PRICE_TABLE",
                        text,vector_count,tblock)
    except Exception:
        return pack("KEEP_OCR","RASTER_INSPECTION_FAILED",text,vector_count,tblock)
    return pack("SKIP_DRAWING_OCR_CANDIDATE","EXPLICIT_DRAWING_TITLE_AND_NATIVE_TITLE_BLOCK_AND_VECTOR_DENSITY_NO_PRICE_OR_LARGE_IMAGE",
                text,vector_count,tblock)

"""Document assistant visual readback of eight already staged V10 OCR-hold rows.

This is a source-image corroboration log, NOT independent engineering
verification or HUMAN_CONFIRMED. Originals and review decisions unchanged.
"""
import json
from decimal import Decimal
from pathlib import Path
from datetime import datetime,timezone
from scripts.v10_stage_remaining8_source import evidence,itemkey
from scripts.v10_stage_three_pdfs import hashfile
from backend.workbench import v9_queue_store as v9
ROOT=v9.ROOT
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
# These exact readbacks came from assistant inspection of *rendered source row*
# JPEGs on 2026-10-19. Codes alone are not unique on original PDF pages.
VISUAL_ITEMS=[
("F0124",6,"2.0","钢结构结构图纸和计算书","1","项","12000.00","12000.00"),
("F0124",6,"1.0","深化设计方案及施工图纸","1","项","180000.00","180000.00"),
("F0124",13,"1.0","结构设计方案","1.00","项","12000.00","12000.00"),
("F0124",13,"2.0","钢结构结构图纸和计算书","1.00","项","12000.00","12000.00"),
("F0124",13,"3.0","代理签章","1.00","项","18000.00","18000.00"),
("F0124",13,"1.0","深化设计方案及施工图纸","1.00","项","180000.00","180000.00"),
("F1006",13,"1.0","项目协调管理费","1","项","30000.00","30000.00"),
("F1005",13,"1.0","项目协调管理费","1","项","30000.00","30000.00")
]
def norm(x):return Decimal(str(x).replace(",",""))
def run():
    records=evidence()
    if len(records)!=len(VISUAL_ITEMS):raise ValueError("AI readback count changed")
    save=[]
    for observed,source in zip(VISUAL_ITEMS,records):
        sid,pg,num,name,q,unit,rate,amount=observed
        if (source["source_id"],int(source["page"]),source["printed_item_no"],source["printed_item_name"],source["printed_unit"])!=(sid,pg,num,name,unit):
            raise ValueError("Original printed identity or source name changed")
        if any(norm(source[z])!=norm(t) for z,t in zip(
               ("printed_qty","printed_unit_rate","printed_amount"),(q,rate,amount))):
            raise ValueError("Direct source-image readback did not match OCR-native printed fields")
        if abs(norm(q)*norm(rate)-norm(amount))>Decimal("0.01"):
            raise ValueError("Readback arithmetic invalid")
        proof=source["proof"]
        if hashfile(proof["row_crop"])!=proof["row_crop_sha256"]:
            raise ValueError("Assistant-inspected source-image crop changed")
        row=v9.item(itemkey(source))
        if not row or row["state"]!="PENDING" or row["original"]["version"]!="V10_NATIVE_IMAGE_OCR_REVIEW_01":
            raise ValueError("Original V9 review queue entry not found as pending")
        save.append(dict(key=itemkey(source),source_id=sid,source_pdf_page=pg,
                   original_printed_ordinal=num,source_image_crop=proof["row_crop"],
                   source_image_crop_SHA256=proof["row_crop_sha256"],
                   AI_source_image_numeric_readback_agrees=True,
                   AI_source_image_name_readback=name,
                   AI_source_image_quantity_readback=q,
                   AI_source_image_unit_readback=unit,
                   AI_source_image_unit_rate_readback=rate,
                   AI_source_image_amount_readback=amount,
                   previous_OCR_price_amount_match_was_missing=True,
                   original_human_verified=False,
                   source_business_price_stage_unverified=True,
                   tax_and_supply_conditions_unverified=True,
                   formal_price_publication_approved=False))
    dest=QA/"V11-EIGHT-PRINTED-PRICE-SOURCE-IMAGE-AI-READBACK.json"
    data=dict(utc=datetime.now(timezone.utc).isoformat(),
       source="Assistant inspected 8 original PDF row raster crops forwarded from user-owned DevSpace workspace",
       AI_visual_readback_corresponds_to_native_fields=8,
       prior_ocr_coordinate_correspondence_not_passed=8,
       manual_engineer_source_signoff_count=0,
       user_RK_decisions_recorded_this_run=0,
       V9_queue_and_original_pdf_unchanged=True,
       items=save)
    dest.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in data.items() if k!="items"},ensure_ascii=False,indent=2))
if __name__=="__main__":run()

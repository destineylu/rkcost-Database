"""Record direct assistant image inspection of six source BOQ row crops.

The assistant inspected screenshot samples of the original machine-rendered
verified PDF on 2026-10-19. AI visual readback != independent person approval.
"""
import csv,json,hashlib
from decimal import Decimal
from datetime import datetime,timezone
from pathlib import Path
from scripts.v10_stage_three_pdfs import hashfile
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
PROOF=QA/"V11-900-ORIGINAL-IMAGE-BOQ-ROW-EVIDENCE.csv"
# Read back from two cropped source-page images visually inspected by
# assistant in this conversation; no original PDF edited.
CHECKS=[
 ("F1232",23,"930701002009","63.48","65.93","4185.24","镀锌钢管安装"),
 ("F1232",23,"931001008007","24.83","3.94","97.83","镀锌钢管安装（给水管保温）"),
 ("F3226",7,"920703012001","2","1737.1","3474.2","旧风机进出风口变径管供货及安装"),
 ("F3226",7,"920703012002","2","2269.1","4538.2","旧风机进出风口变径管供货及安装"),
 ("F3095",12,"920205002001","59","110.85","6540.15","电动机检查接线及调试"),
 ("F3012",13,"920204007001","2","305.69","611.38","旧强电箱拆除")
]
def run():
    with PROOF.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    result=[]
    for sid,page,code,q,p,a,note in CHECKS:
        matches=[r for r in rows if (r["source_id"],int(r["source_pdf_page"]),r["printed_item_code"])==(sid,page,code)]
        if len(matches)!=1:raise ValueError("Sample source row identity not unique")
        row=matches[0]
        if [Decimal(row[k].replace(",","")) for k in
                ("quantity","comprehensive_rate","amount")]!=[Decimal(v) for v in (q,p,a)]:
            raise ValueError("Original visual field readback not equal OCR proposal")
        if Decimal(q)*Decimal(p)-Decimal(a)>Decimal(".01"):
            raise ValueError("Sample image readback math failed")
        if not Path(row["machine_ocr_image_path"]).is_file() or hashfile(row["machine_ocr_image_path"])!=row["machine_image_expected_sha256"]:
            raise ValueError("Source-page raster SHA failed")
        result.append(dict(source_id=sid,source_pdf_page=page,printed_item_code=code,
             AI_image_readback_item_name_fragment=note,
             AI_image_readback_quantity=q,AI_image_readback_price=p,AI_image_readback_amount=a,
             referenced_full_page_ocr_render_path=row["machine_ocr_image_path"],
             referenced_full_page_sha256=row["machine_image_expected_sha256"],
             matching_machine_source_row_key=row["row_evidence_key"],
             only_selected_visual_sample=True,
             explicitly_not_engineer_approved=True,formal_price_publish_count=0))
    data=dict(utc=datetime.now(timezone.utc).isoformat(),
       selected_AI_visual_sample_rows=len(result),
       claims_for_other_894_OCR_candidates=None,
       human_accountant_or_engineer_approved_rows=0,
       samples=result)
    dest=QA/"V11-BOQ-SOURCE-IMAGE-AI-SIX-ROW-SPOTCHECK.json"
    dest.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in data.items() if k!="samples"},ensure_ascii=False,indent=2))
if __name__=="__main__":run()

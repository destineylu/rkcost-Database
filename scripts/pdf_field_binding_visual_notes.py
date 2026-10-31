"""Record visual inspection decisions separately from mechanical table-cell matching.

Decision notes below come from looking at the saved original-PDF clips; they
must never be treated as business price approvals.
"""
from pathlib import Path
import json,collections
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"data/pdf-corpus-full-completion-01/field-binding-qa-01"
source=[json.loads(s) for s in (OUT/"golden-review-50.jsonl").read_text(encoding="utf8").splitlines() if s.strip()]
ISSUES={
"QA007":("FALSE_POSITIVE_EXCLUDED","原文是楼层与面积备注，非造价行；新程序不再生成该报价。"),
"QA006":("NON_NUMERIC_PRICE_REVIEW","单价为破折号，合价是 by client，原图不能支持数值报价。"),
"QA029":("MERGED_AMOUNT_CELL","原图第1行合价5500，第2行11200；PyMuPDF 将两行金额并入一个文字格；机器行需待复核。"),
"QA031":("OCR_ITEM_NAME_MISMATCH","原图项目名称为更换机油(含废油回收)，PDF 文字层误成机汕；计算可能正确，但名称不能据此认定准确。"),
"QA032":("BRAND_TEXT_UNCERTAIN","纸框过滤器供应商品牌小字与PDF文字层存在可能的赛诺/赛谱差异，品牌字段应留待更高清核验。"),
"QA018":("STAMP_OVERLAP_REVIEW","原图印章压住部分区域，量价字段可见但项目特征不宜自动确认。"),
"QA048":("AUDIT_STAGE_REVIEW","预算审核对比表含送审、审定两套价格，阶段归属已经映射，仍需审核价格语义。"),
"QA049":("AUDIT_STAGE_REVIEW","人材机审定对比表价格阶段分组较复杂，禁止视为普通单价。"),
"QA050":("AUDIT_STAGE_REVIEW","人材机审定对比表价格阶段分组较复杂，禁止视为普通单价。")
}
out=[]
for item in source:
    sid=item["sample_id"]
    code,note=ISSUES.get(sid,("IMAGE_INSPECTED_SOURCE_CELL_AGREEMENT","已查看原 PDF 行与表头截图；对照的是源表列与文字层，未作业务价格批准。"))
    out.append({
        "sample_id":sid,"source_id":item["source_id"],"page_number":item["page_number"],
        "visual_clip":item["image"],"zoom_clip":("zoom-"+sid+".jpg") if (OUT/("zoom-"+sid+".jpg")).exists() else None,
        "visual_inspection_completed":True,
        "visual_adjudication":code,"note":note,
        "source_table_cell_alignment":item["new_full_match"],
        "row_extractable":item["expected_from_printed_headers_and_pdf_cells"] is not None,
        "trusted_price_promoted":False,
        "machine_output_still_pending_visual_or_review":True,
        "human_business_approval":False,
    })
(OUT/"visual-adjudication-50.jsonl").write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in out),encoding="utf8")
print(json.dumps({"visually_inspected":len(out),"matched_to_table":sum(x["source_table_cell_alignment"] for x in out),
                   "issue_categories":dict(collections.Counter(x["visual_adjudication"] for x in out))},
                 ensure_ascii=False,indent=2))

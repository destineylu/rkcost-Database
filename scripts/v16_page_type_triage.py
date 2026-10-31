"""Conservative machine page-type triage for the 14,265-page PDF corpus.

Separates likely engineering drawings/title pages from pages with pricing
signals. This does not mark source-price truth or approve/omit records.
Reads source evidence and writes separate CSV/JSON reports only.
"""
from __future__ import annotations
import csv,json,re,sqlite3,unicodedata
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
MACHINE=BASE/"machine-drafts.sqlite3"
OUT=BASE/"v16-full-source-acceptance"
DB=OUT/"v16-all-1349-source-ledger.sqlite3"
DEST=OUT/"v16-row-candidate-triage"
DEST.mkdir(parents=True,exist_ok=True)
PRICE_TERMS=[
 "报价对比表","投标报价","报价单","材料报价","工程量清单","分部分项",
 "综合单价","单价措施","送审金额","审定金额","审减金额","合价","金额",
 "工程量","数量","含税单价","不含税单价","结算价","合同价","总价","价税","税率",
 "预算价","清单计价","计价表","单价分析"]
DRAWING_TERMS=[
 "平面图","系统图","原理图","施工图","详图","立面图","剖面图","节点图",
 "布置图","接线图","线路图","图纸目录","图纸编号","图号","比例","图签",
 "机电图","设计说明","设计总说明","设备定位图","管线综合图","流程图",
 "电气原理","控制原理","水系统原理图","空调水系统"]
TITLE_TERMS=[
 "项目名称","图纸编号","图号","设计单位","制图","校核","审核","审定",
 "图纸用途","出图日期","设计日期","图纸目录","施工图","专业负责人",
 "Approval","Quotation","Tender","Construction","As-Built","Issued For"]
# 数量/工程量单独出现时也可能是图纸标注，不足以证明有计价表。
STRONG_PRICE_TERMS=[
 "报价对比表","投标报价","报价单","材料报价","工程量清单","分部分项",
 "综合单价","单价措施","送审金额","审定金额","审减金额","合价","金额",
 "含税单价","不含税单价","结算价","合同价","总价","价税","税率",
 "预算价","清单计价","计价表","单价分析"]
TECH_TERMS=[
 "暖通","给排水","电气","消防","风管","水系统","管道","机电","配电",
 "配电箱","回路","桥架","阀门","水泵","风机","管线","设备编号","图纸"]
def norm(s):
 return "".join(c for c in unicodedata.normalize("NFKC",str(s or "")).lower() if not c.isspace())
def read_ocr(path):
 if not path or not Path(path).is_file():return []
 try:
  j=json.loads(Path(path).read_text("utf8"))
  texts=j.get("rec_texts") or j.get("texts") or []
  if not texts and isinstance(j.get("res"),dict):texts=j["res"].get("rec_texts") or []
  return [str(x) for x in texts if str(x).strip()]
 except Exception:return []
def hit_terms(text,terms):
 n=norm(text)
 return [t for t in terms if norm(t) in n]
def classify(row,screen,texts,region_count):
 blob=" ".join(texts)
 price=hit_terms(blob,PRICE_TERMS)
 strong_price=hit_terms(blob,STRONG_PRICE_TERMS)
 drawing=hit_terms(blob,DRAWING_TERMS)
 title=hit_terms(blob,TITLE_TERMS)
 tech=hit_terms(blob,TECH_TERMS)
 machine_rows=int(row["original_drafts"])
 candidate_rows=int(screen.get("unmatched_hypothetical_price_rows") or 0)
 row_state=screen.get("status","")
 if candidate_rows>0 or row_state=="SOURCE_PAGE_NUMERIC_TRIPLES_RECONCILED_MACHINE_ONLY":
  category="PRICE_ROW_CANDIDATE_EVIDENCE"
  rationale="几何筛查已产生量价候选；优先进行数字独立复读与原图列归属确认"
  priority="P0"
 elif machine_rows>0:
  category="EXISTING_MACHINE_PRICE_DRAFTS"
  rationale="已有机器报价草稿；仍需字段、金额与源行完整性验收"
  priority="P1"
 elif len(strong_price)>=1:
  category="PRICE_TERMS_PRESENT_NO_RECONCILED_ROW"
  rationale="文字中存在明确价格/计价术语，但行级量价结构未能对齐；不能自动排除报价页"
  priority="P1"
 elif len(drawing)>=3 and len(title)>=1 and len(tech)>=2 and region_count>=8:
  category="LIKELY_ENGINEERING_DRAWING_NONPRICE"
  rationale="检测到多种图纸/图签及专业术语；仅出现数量/工程量等弱术语，不构成价格表证据"
  priority="P3"
 elif len(title)>=2 and len(strong_price)==0 and region_count>0:
  category="LIKELY_COVER_TITLE_OR_DRAWING_INDEX"
  rationale="图纸标题栏/项目封面信号较强，无明确价格表术语；不作为已确认非报价"
  priority="P3"
 elif ((len(drawing)>=1 and len(tech)>=1 and region_count>=12) or
       (len(tech)>=3 and region_count>=40)) and len(strong_price)==0:
  category="POSSIBLE_TECHNICAL_DRAWING_NO_PRICE_ROW"
  rationale="工程技术图样信号明显，但标题/表头证据不足以自动定为非报价页"
  priority="P2"
 else:
  category="UNCLASSIFIED_NO_PRICE_ROW_PROOF"
  rationale="当前机器证据不足以确认报价页或非报价页，保留待审"
  priority="P2"
 return dict(category=category,priority=priority,rationale=rationale,
  price_terms=";".join(price),strong_price_terms=";".join(strong_price),
  drawing_terms=";".join(drawing),title_block_terms=";".join(title),
  technical_terms=";".join(tech),price_term_count=len(price),
  strong_price_term_count=len(strong_price),drawing_term_count=len(drawing),
  title_term_count=len(title),technical_term_count=len(tech),
  independent_v6_text_regions=region_count,source_truth_verified=False)
def main():
 with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
  page_rows=db.execute("""SELECT page_key,source_sha,source_id,page,ocr_status,original_drafts,
    machine_issue_reason,original_ocr_json,independent_recognized_count,
    independent_det_status,independent_rec_status
    FROM pages ORDER BY source_id,page""").fetchall()
  screens={r[0]:dict(status=r[1],unmatched_hypothetical_price_rows=r[2],
                     arithmetic_compatible_table_rows=r[3])
     for r in db.execute("SELECT page_key,status,unmatched_hypothetical_price_rows,arithmetic_compatible_table_rows FROM source_page_row_screen")}
  region_text=defaultdict(list)
  for pagekey,text,score in db.execute("SELECT page_key,ocrv6_text,ocrv6_score FROM independent_recognized_regions"):
   if text and float(score)>=.45:region_text[pagekey].append(str(text))
  region_counts=dict(db.execute("SELECT page_key,count(*) FROM independent_recognized_regions GROUP BY page_key").fetchall())
 with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
  src={sha:path for sha,path in db.execute("SELECT sha,source_path FROM source_documents")}
 result=[]
 for pagekey,sha,sid,page,ocr_status,drafts,issue,ocrpath,rec_count,det_state,rec_state in page_rows:
  original=read_ocr(ocrpath)
  texts=original+region_text.get(pagekey,[])
  # preserve original and independent text provenance in counts; no OCR output is authoritative.
  sc=screens.get(pagekey,{})
  r=classify(dict(original_drafts=drafts),sc,texts,region_counts.get(pagekey,0))
  result.append(dict(source_id=sid,page=page,source_sha256=sha,source_pdf_path=src.get(sha,""),
    original_ocr_status=ocr_status,original_machine_drafts=drafts,
    original_machine_issue_reason=issue,independent_detector_status=det_state,
    independent_text_readback_status=rec_state,
    row_screen_status=sc.get("status","NOT_SCREENED"),
    numeric_gap_candidates=sc.get("unmatched_hypothetical_price_rows",0),
    arithmetic_compatible_rows=sc.get("arithmetic_compatible_table_rows",0),
    original_ocr_text_tokens=len(original),combined_text_token_count=len(texts),
    **r))
 # prioritise price evidence and ambiguous pages, then likely drawings/covers
 order={"P0":0,"P1":1,"P2":2,"P3":3}
 result.sort(key=lambda x:(order[x["priority"]],x["source_id"],int(x["page"])))
 out=DEST/"V16-14265-PAGE-TYPE-TRIAGE.csv"
 with out.open("w",encoding="utf-8-sig",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(result[0].keys()));w.writeheader();w.writerows(result)
 errors=[r for r in result if r["original_ocr_status"]=="ERROR"]
 with (DEST/"V16-13-ORIGINAL-OCR-ERROR-PAGE-TRIAGE.csv").open("w",encoding="utf-8-sig",newline="") as f:
  w=csv.DictWriter(f,fieldnames=list(result[0].keys()));w.writeheader();w.writerows(errors)
 counts=Counter(r["category"] for r in result)
 errcounts=Counter(r["category"] for r in errors)
 summary=dict(source_PDFs=1349,pages=len(result),machine_page_type_triage_counts=dict(counts),
  original_OCR_error_pages=len(errors),original_OCR_error_page_classification=dict(errcounts),
  likely_drawing_or_cover_pages=sum(r["category"] in ("LIKELY_ENGINEERING_DRAWING_NONPRICE","LIKELY_COVER_TITLE_OR_DRAWING_INDEX") for r in result),
  page_type_classification_is_machine_hypothesis=True,source_price_row_recall_known=False,
  source_visual_verified_pages=0,source_truth_verified_pages=0,formal_price_publications=0,
  report=str(out),original_error_report=str(DEST/"V16-13-ORIGINAL-OCR-ERROR-PAGE-TRIAGE.csv"))
 (DEST/"V16-PAGE-TYPE-TRIAGE-SUMMARY.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

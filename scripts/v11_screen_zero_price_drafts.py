"""V11 zero-draft price-filename PDF pages independent OCR evidence triage.

All source PDFs and full OCR DB strictly read-only. Source-page OCR tokens,
NOT just filenames, determine highest-priority likely missed price tables.
No accuracy rates or false 'source verified price rows' asserted.
"""
from __future__ import annotations
import sqlite3,json,csv,re,hashlib
from pathlib import Path
from contextlib import closing
from collections import Counter,defaultdict
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
DB=BASE/"machine-drafts.sqlite3"
TITLE=re.compile(r"清单|工程量|报价|结算|预算|造价|询价|计价|单价|报价单|quotation|BOQ|unit.price|价格",re.I)
HEAD=re.compile(r"单价|合价|总价|金额|数量|工程量|综合单价|价税合计|报价|unit\s*price|amount|qty|quantity|price|rate",re.I)
COST=re.compile(r"单价|含税单价|不含税单价|综合单价|unit\s*price|price|rate",re.I)
TOTAL=re.compile(r"合价|总价|金额|小计|总计|合计|总金额|amt|amount|total",re.I)
QTY=re.compile(r"数量|工程量|计量|qty|quantity",re.I)
MONEY=re.compile(r"(?:[¥￥]\s*)?\d{1,3}(?:,\d{3})+(?:\.\d+)?$|^\d{3,}(?:\.\d{1,3})?$|^\d+\.\d{2}$")
DRAW=re.compile(r"结构图|平面图|施工图|布置图|设计说明|图例|设备原理图|竣工图|节点图",re.I)
def csv_atomic(p,rows,head):
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=head,extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    tmp.replace(p)
def run():
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        rows=[dict(zip(("source_id","page","source_sha","source_path","method","ocr_json","draft_count","native_chars","reason"),r)) for r in db.execute("""
          select c.source_id,c.page_number,c.source_sha256,d.source_path,c.method,
                 c.ocr_json,c.draft_count,c.native_text_chars,c.review_reason
          from machine_page_checkpoint c join source_documents d on d.sha=c.source_sha256
          where c.draft_count=0 and c.status!='ERROR'
          order by c.source_id,c.page_number
        """)]
    candidates=[x for x in rows if TITLE.search(Path(x["source_path"]).name)]
    if len(candidates)!=1542:raise ValueError("Frozen price-title zero-draft cohort changed")
    result=[];count=Counter();source=defaultdict(Counter)
    for n,x in enumerate(candidates,1):
        tokens=[];scores=[];boxes=[]
        ocrpath=x["ocr_json"]
        if ocrpath and Path(ocrpath).is_file():
            try:
                payload=json.loads(Path(ocrpath).read_text("utf8"))
                tokens=[str(t).strip() for t in payload.get("rec_texts",[]) if isinstance(t,str) and str(t).strip()]
                boxes=payload.get("rec_boxes") or []
                scores=payload.get("rec_scores") or []
            except (ValueError,OSError):count["ocr_json_read_failure"]+=1
        head=[t for t in tokens if HEAD.search(t)]
        unit=[t for t in tokens if COST.search(t)]
        amount=[t for t in tokens if TOTAL.search(t)]
        quantity=[t for t in tokens if QTY.search(t)]
        numbers=[t for t in tokens if MONEY.fullmatch(t.strip())]
        full_header=bool(unit and amount and quantity)
        any_price=bool(unit and amount)
        is_drawing=bool(DRAW.search(Path(x["source_path"]).name))
        if full_header and len(numbers)>=8:
            risk="P0_OCR_FULL_PRICE_TABLE_HEADER_AND_MANY_MONEY_TOKENS"
        elif any_price and len(numbers)>=5:
            risk="P1_OCR_PRICE_AND_AMOUNT_HEADERS_WITH_MONEY"
        elif len(numbers)>=18 and len(head)>=2:
            risk="P1_OCR_NUMERIC_TABLE_LIKELY"
        elif len(numbers)>=5 and head:
            risk="P2_OCR_POSSIBLE_PRICE_TABLE"
        elif not tokens:
            risk="P2_ZERO_OCR_TEXT_IN_PRICE_NAMED_PDF"
        else:
            risk="P3_WEAK_OCR_PRICE_EVIDENCE"
        if is_drawing:risk="P3_DRAWING_NAMED_OVERRIDE_REVIEW"
        data=dict(source_id=x["source_id"],page=x["page"],source_sha=x["source_sha"],
                  source_pdf=x["source_path"],method=x["method"],
                  previous_machine_drafts=0,ocr_json=ocrpath or "",
                  risk=risk,ocr_tokens=len(tokens),money_shaped_ocr_tokens=len(numbers),
                  price_headings=";".join(unit[:5]),amount_headings=";".join(amount[:5]),
                  quantity_headings=";".join(quantity[:5]),
                  headers_combined=";".join(head[:8]),
                  first_money_tokens=";".join(numbers[:10]),native_pdf_text_chars=x["native_chars"],
                  source_page_count_original_printed_prices_not_verified=True,
                  not_verified_missing_price_lines=True,
                  required_next_step="Original PDF source layout + repeated amount/qty co-row evidence")
        result.append(data);source[x["source_id"]][risk]+=1;count[risk]+=1
        if n%300==0:print("PAGES_SCREENED",n,"of",len(candidates),flush=True)
    result.sort(key=lambda x:(int(x["risk"][1]),-x["money_shaped_ocr_tokens"],x["source_id"],x["page"]))
    filename=QA/"V11-PRICE-NAMED-ZERO-DRAFT-OCR-SCREEN.csv"
    csv_atomic(filename,result,list(result[0]))
    src=[]
    for sid,vals in source.items():
        subset=[x for x in result if x["source_id"]==sid]
        src.append(dict(source_id=sid,total_affected_zero_draft_pages=len(subset),
                        highest_priority=min(x["risk"] for x in subset),
                        P0_price_pages=vals["P0_OCR_FULL_PRICE_TABLE_HEADER_AND_MANY_MONEY_TOKENS"],
                        P1_pages=sum(n for k,n in vals.items() if k.startswith("P1")),
                        P2_pages=sum(n for k,n in vals.items() if k.startswith("P2")),
                        source_pdf=subset[0]["source_pdf"],
                        pricing_accuracy_or_recall_not_yet_measured=True))
    src.sort(key=lambda x:(-x["P0_price_pages"],-x["P1_pages"],-x["P2_pages"],x["source_id"]))
    csv_atomic(QA/"V11-PRICE-ZERO-DRAFT-PDF-PRIORITIES.csv",src,list(src[0]))
    report=dict(utc=datetime.now(timezone.utc).isoformat(),
         source_PDFs=len(src),zero_machine_price_title_pages=len(result),
         OCR_token_triage_count=dict(count),strong_header_pages=count["P0_OCR_FULL_PRICE_TABLE_HEADER_AND_MANY_MONEY_TOKENS"],
         P0_source_PDF_count=len({x["source_id"] for x in result if x["risk"].startswith("P0")}),
         machine_price_rows_added=0,
         original_page_content_visual_verified=False,
         source_pdf_price_line_count_not_evaluated=True,
         existing_machine_and_v9_unchanged=True)
    (QA/"V11-ZERO-DRAFT-SCREEN-SUMMARY.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

"""V11: independent BOQ column-geometry checks on OCRed zero-draft pages.

Machine SQLite / original PDF and parser modules are read-only.
An output row needs a BOQ header and *separate* numeric OCR boxes for
quantity, integrated rate, printed amount; strictly q*rate~amount.
Not final visual approval and not a guarantee of row completeness.
"""
from __future__ import annotations
import csv,json,re,sqlite3,hashlib
from collections import Counter,defaultdict
from pathlib import Path
from decimal import Decimal,InvalidOperation
from contextlib import closing
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
DB=BASE/"machine-drafts.sqlite3"
SCREEN=QA/"V11-PRICE-NAMED-ZERO-DRAFT-OCR-SCREEN.csv"
COLS={"quantity":("工程量",),"rate":("综合单价",),"amount":("合价",),
      "unit":("计量单位",),"item_name":("子目名称","子日名称"),
      "item_code":("子目编码","子日编码")}
NUM=re.compile(r"^\s*[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.\d{1,4})?\s*$")
CODE=re.compile(r"(?<!\d)\d{9,12}(?!\d)")
def dec(x):
    t=str(x).replace(",","").strip()
    if not NUM.fullmatch(str(x)):return None
    try:return Decimal(t)
    except InvalidOperation:return None
def write_csv(path,records,headers):
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        wr=csv.DictWriter(f,fieldnames=headers,extrasaction="ignore")
        wr.writeheader()
        for r in records:wr.writerow(r)
    temp.replace(path)
def closest(hits,pos,tol):
    matches=[(abs(h["center_x"]-pos),h) for h in hits if abs(h["center_x"]-pos)<tol]
    if len(matches)==0:return None
    matches.sort(key=lambda x:x[0])
    if len(matches)>1 and abs(matches[0][0]-matches[1][0])<3:return None
    return matches[0][1]
def run():
    with SCREEN.open("r",encoding="utf-8-sig",newline="") as f:
        screen=[r for r in csv.DictReader(f) if r["risk"].startswith("P0")]
    if len(screen)!=362:raise ValueError("P0 zero-draft source cohort changed")
    target_ids={(r["source_id"],int(r["page"])) for r in screen}
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        entries={(sid,int(p)):(src,sha,ocr,img,count) for sid,p,src,sha,ocr,img,count in db.execute("""
          select c.source_id,c.page_number,d.source_path,c.source_sha256,
                 c.ocr_json,c.image_path,c.draft_count
          from machine_page_checkpoint c join source_documents d on c.source_sha256=d.sha
          where c.draft_count=0 and c.status!='ERROR'
        """) if (sid,int(p)) in target_ids}
    results=[];page_reports=[];reason=Counter()
    sha_verified=set()
    for n,row in enumerate(screen,1):
        sid=row["source_id"];page=int(row["page"])
        rec=entries.get((sid,page))
        if not rec:
            raise ValueError("Source checkpoint or zero-draft status changed "+sid)
        path,sha,jp,img,old=rec
        if not jp or not Path(jp).is_file():
            reason["ocr_missing"]+=1;continue
        o=json.loads(Path(jp).read_text("utf8"))
        toks=[]
        for i,(t,b) in enumerate(zip(o.get("rec_texts",[]),o.get("rec_boxes",[]))):
            text=str(t).strip()
            if not text or not isinstance(b,list) or len(b)<4:continue
            x0,y0,x1,y1=map(float,b[:4])
            toks.append(dict(text=text,box=[x0,y0,x1,y1],center_x=(x0+x1)/2,
                        center_y=(y0+y1)/2,score=float(o.get("rec_scores",[])[i]) if i<len(o.get("rec_scores",[])) else 0))
        all_text=" ".join(x["text"] for x in toks)
        if not ("分部分项工程和单价措施" in all_text or "分部分项工程和单价措施" in str(row["headers_combined"])):
            reason["not_canonical_boq_heading"]+=1;continue
        headers={}
        for role,aliases in COLS.items():
            candidates=[t for t in toks if t["text"] in aliases and t["center_y"]<min(900,max(x["center_y"] for x in toks))]
            candidates.sort(key=lambda z:z["center_y"])
            if candidates:headers[role]=candidates[0]
        if not all(k in headers for k in ("quantity","rate","amount","unit","item_name","item_code")):
            reason["header_columns_incomplete"]+=1;continue
        anchor_y=max(headers[x]["center_y"] for x in ("quantity","rate","amount"))
        if max(headers[x]["center_y"] for x in ("quantity","rate","amount"))-min(headers[x]["center_y"] for x in ("quantity","rate","amount"))>60:
            reason["not_single_header_band"]+=1;continue
        qx,px,ax=[headers[k]["center_x"] for k in ("quantity","rate","amount")]
        if not(qx+25<px<ax-25):
            reason["column_order_not_trusted"]+=1;continue
        if ax-qx<135:reason["column_separation_insufficient"]+=1;continue
        quantity_col=[t for t in toks if t["center_y"]>anchor_y+36 and abs(t["center_x"]-qx)<39 and dec(t["text"]) is not None]
        rate_col=[t for t in toks if t["center_y"]>anchor_y+36 and abs(t["center_x"]-px)<42 and dec(t["text"]) is not None]
        amount_col=[t for t in toks if t["center_y"]>anchor_y+36 and abs(t["center_x"]-ax)<42 and dec(t["text"]) is not None]
        accepted=0
        for a in amount_col:
            yc=a["center_y"]
            qnear=[q for q in quantity_col if abs(q["center_y"]-yc)<=11]
            pnear=[p for p in rate_col if abs(p["center_y"]-yc)<=11]
            if len(qnear)!=1 or len(pnear)!=1:continue
            q,p=qnear[0],pnear[0]
            qv,pv,av=dec(q["text"]),dec(p["text"]),dec(a["text"])
            if qv is None or pv is None or av is None or qv<=0 or pv<0 or av<0:continue
            diff=abs(qv*pv-av)
            if diff>Decimal(".015"):continue
            # At least one original line identifier; item name may be
            # multi-line in large merged cells and is not invented here.
            no_x=headers["item_code"]["center_x"]
            code_candidates=[t for t in toks if abs(t["center_x"]-no_x)<72
                         and abs(t["center_y"]-yc)<25 and (CODE.search(t["text"]) or t["text"].isdigit())]
            if len(code_candidates)<1:continue
            candidate_code=min(code_candidates,key=lambda v:abs(v["center_y"]-yc))
            m=CODE.search(candidate_code["text"])
            printed_code=m.group(0) if m else candidate_code["text"]
            if not (re.fullmatch(r"\d{1,5}",printed_code) or CODE.fullmatch(printed_code)):
                continue
            # source verification: checked at PDF (not OCR image) SHA level,
            # and per-row original OCR boxes remain attached as provenance.
            if sha not in sha_verified:
                h=hashlib.sha256()
                with Path(path).open("rb") as pdf:
                    for chunk in iter(lambda:pdf.read(1<<20),b""):h.update(chunk)
                if h.hexdigest()!=sha:raise ValueError("Original source SHA changed")
                sha_verified.add(sha)
            unit_tokens=[t for t in toks if abs(t["center_x"]-headers["unit"]["center_x"])<40
                             and abs(t["center_y"]-yc)<16]
            unit=min(unit_tokens,key=lambda z:abs(z["center_y"]-yc))["text"] if unit_tokens else ""
            # The direct OCR item-name at the row baseline can be missing for
            # tall multi-line project descriptions, mark as provisional.
            name_tokens=[t for t in toks if abs(t["center_x"]-headers["item_name"]["center_x"])<65
                             and abs(t["center_y"]-yc)<29
                             and t not in (q,p,a,candidate_code)]
            name=min(name_tokens,key=lambda z:abs(z["center_y"]-yc))["text"] if name_tokens else ""
            rowkey=hashlib.sha256((sha+"|"+str(page)+"|"+printed_code+"|"+str(yc)).encode()).hexdigest()[:18]
            results.append(dict(source_id=sid,source_pdf_page=page,source_sha256=sha,source_pdf=path,
                  printed_item_code=printed_code,item_name_ocr_fragment=name,
                  unit_ocr=unit,quantity=q["text"],comprehensive_rate=p["text"],
                  amount=a["text"],independent_amount_product=str(qv*pv),
                  arithmetic_difference=str(diff),
                  quantity_ocr_confidence=round(q["score"],4),
                  rate_ocr_confidence=round(p["score"],4),
                  amount_ocr_confidence=round(a["score"],4),
                  printed_row_baseline_y=round(yc,2),row_evidence_key=rowkey,
                  printed_cells_ocr_box_json=json.dumps({k:v["box"] for k,v in
                           (("quantity",q),("comprehensive_rate",p),("amount",a),("printed_code",candidate_code))}),
                  source_stage="MACHINE_OCR_COLUMN_ALIGNMENT_NOT_VISUALLY_APPROVED",
                  amount_field_is_ocr_not_native_pdf=True,
                  project_feature_or_rate_type_may_be_incomplete=True,
                  existing_machine_drafts=0))
            accepted+=1
        reason["geometry_checked_pages"]+=1
        reason["found_candidate_rows"]+=accepted
        page_reports.append(dict(source_id=sid,page=page,source_pdf=path,
                            headers_q_rate_amount_x=f"{qx:.1f},{px:.1f},{ax:.1f}",
                            independent_numeric_row_proposals=accepted,
                            original_machine_draft_count=0,
                            number_of_source_original_printed_rows_NOT_VERIFIED=True))
        if n%100==0:print("COL_CHECK",n,"/",len(screen),"candidate_rows",len(results),flush=True)
    if results:
        ids=[x["row_evidence_key"] for x in results]
        if len(ids)!=len(set(ids)):raise ValueError("OCR row evidence key collision")
    write_csv(QA/"V11-ZERO-DRAFT-BOQ-STRICT-ROW-PROPOSALS.csv",results,
              list(results[0]) if results else ["source_id"])
    write_csv(QA/"V11-ZERO-DRAFT-BOQ-PAGE-COUNTS.csv",page_reports,
              list(page_reports[0]) if page_reports else ["source_id"])
    summary=dict(utc=datetime.now(timezone.utc).isoformat(),
      screened_zero_draft_price_pages=len(screen),
      canonical_table_pages_checked=reason["geometry_checked_pages"],
      arithmetic_consistent_same_row_OCR_proposals=len(results),
      source_pdfs_with_proposals=len({r["source_id"] for r in results}),
      pages_with_proposals=len({(r["source_id"],r["source_pdf_page"]) for r in results}),
      OCR_provenance_all_suspects_not_approved=True,
      source_image_human_visual_check_completed_for_all=False,
      original_machine_data_untouched=True,
      v9_candidate_queue_untouched=True,
      reasons=dict(reason))
    (QA/"V11-ZERO-DRAFT-BOQ-STRICT-ROW-SUMMARY.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

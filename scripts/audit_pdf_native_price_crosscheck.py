"""Independent conservative printed PDF-native text cross-check.

Only pages with usable embedded PDF text are eligible. Source-native text is
not an image/visual truth label. Flags "unmatched printed priced-line" require
a line with printed item ordinal + qty + unit + rate + amount, arithmetic exact
to 0.01. They remain hypotheses until source layout/visual review.
"""
from __future__ import annotations
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
import argparse,csv,json,re,sqlite3,sys

try:import pymupdf
except ImportError:import fitz as pymupdf

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
OUT=BASE/"quality-precision-20261019"
DB=BASE/"machine-drafts.sqlite3"
NUMBER=r"[-+]?\d[\d,]*(?:\.\d+)?"
MONEY=r"[-+]?\d[\d,]*\.\d{1,3}"
UNITS=r"项|个|台|套|张|米|只|组|箱|件|吨|根|块|盘|次|天|人|平方米|立方米|延米|㎡|m²|m2|m3|kg|km|M|m|Sm|Lm|Nos?|Sum|Job|Pics?|Points?|Times?|Circuit|Set|Unit|lot|ea|pcs"
PRICE_ROW=re.compile(r"^\s*(?P<serial>\d{1,3}(?:\.\d{1,3}){0,3})\s+"
 r"(?P<item>.{3,190}?)\s{2,}"
 r"(?P<qty>\d+(?:\.\d+)?)\s+(?P<unit>"+UNITS+r")\s+"
 r"(?P<rate>"+MONEY+r")\s+(?P<amt>"+MONEY+r")(?=\s|$)",re.I)
EXCLUDE=re.compile(r"subtotal|grand.total|合计|总价|总计|小计|优惠|折扣|tax|vat|税金|税率|discount|by.client|甲供",re.I)

def money(s):
    try:return Decimal(str(s).replace(",",""))
    except InvalidOperation:return None

def atomic_csv(path,rows,headers):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=headers,extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    tmp.replace(path)

def scan(max_pages=0,start=0):
    OUT.mkdir(exist_ok=True,parents=True)
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        pages=[dict(r) for r in db.execute("""
            select c.source_id,c.page_number,c.source_sha256,c.status,c.method,
                   c.draft_count,c.native_text_chars,c.page_key,d.source_path
            from machine_page_checkpoint c join source_documents d on c.source_sha256=d.sha
            where c.status!='ERROR' and c.native_text_chars>=100
            order by c.source_sha256,c.page_number
        """)]
        original=[dict(r) for r in db.execute("""
            select source_sha256,page_number,draft_id,unit,quantity,unit_price,amount
            from machine_row_drafts
        """)]
    existing=defaultdict(list)
    for r in original:
        existing[(r["source_sha256"],r["page_number"])].append(r)
    total_eligible=len(pages)
    # Highest-yield source-native check first; never assert that unchecked pages are correct.
    price_hint=re.compile(r"清单|工程量|报价|结算|预算|造价|询价|计价|单价|quotation|BOQ|unit.price|价格",re.I)
    pages.sort(key=lambda p:(0 if price_hint.search(Path(p["source_path"]).name)
                            else 1 if p["method"]=="NATIVE" else 2,
                             p["source_sha256"],p["page_number"]))
    if start<0 or start>=total_eligible:raise ValueError("Bad native page audit offset")
    end=min(start+max_pages,total_eligible) if max_pages else total_eligible
    pages=pages[start:end]
    suffix=f"-part-{start:05d}-{end:05d}" if max_pages else ""
    groups=defaultdict(list)
    for p in pages:groups[(p["source_sha256"],p["source_path"])].append(p)
    count=Counter();candidates=[];errors=[];pages_with_suspects=set()
    def compact_numeric(x):
        if x is None:return None
        try:return money(x)
        except Exception:return None
    for i,((sha,path),pagedata) in enumerate(groups.items(),1):
        try:
            with pymupdf.open(path) as document:
                for p in pagedata:
                    try:
                        pg=document[p["page_number"]-1]
                        lines=pg.get_text("text",sort=True).splitlines()
                        count["native_pages_inspected"]+=1
                        per_page_seen=set()
                        for line in lines:
                            m=PRICE_ROW.match(line)
                            if not m or EXCLUDE.search(m["item"]):continue
                            q=compact_numeric(m["qty"])
                            rate=compact_numeric(m["rate"])
                            amt=compact_numeric(m["amt"])
                            if None in (q,rate,amt) or q<=0 or rate<0 or amt<0:
                                continue
                            if abs(q*rate-amt)>Decimal(".01"):continue
                            key=(m["serial"],str(q),m["unit"].lower(),str(rate),str(amt))
                            if key in per_page_seen:continue
                            per_page_seen.add(key)
                            count["source_line_arithmetic_evidence"]+=1
                            matches=[]
                            for row in existing.get((sha,p["page_number"]),[]):
                                a,b,c=(compact_numeric(row[k]) for k in ("quantity","unit_price","amount"))
                                if None not in (a,b,c) and (q,rate,amt)==(a,b,c):
                                    matches.append(row)
                            status=("MACHINE_NUMERIC_TRIPLE_CORROBORATED" if matches else
                                    "SOURCE_PRINTED_PRICE_LINE_NOT_MATCHED_TO_DRAFT")
                            count[status]+=1
                            if not matches:
                                pages_with_suspects.add((sha,p["page_number"]))
                                candidates.append(dict(source_id=p["source_id"],
                                   page=p["page_number"],page_key=p["page_key"],
                                   source_sha=sha,source_pdf=path,
                                   machine_page_status=p["status"],
                                   machine_drafts=p["draft_count"],
                                   printed_item_no=m["serial"],
                                   printed_item_name=m["item"].strip(),
                                   printed_qty=m["qty"],printed_unit=m["unit"],
                                   printed_unit_rate=m["rate"],printed_amount=m["amt"],
                                   source_text_line=line,
                                   printed_line_arith_check="EXACT_CENT_MATCH",
                                   matched_machine_draft_count=0,
                                   source_human_visual_confirmation=False,
                                   evidence_level="NATIVE_PDF_TEXT_ONLY_UNVERIFIED",
                                   risk="P1_SOURCE_PRICE_LINE_WITHOUT_EXACT_MACHINE_QTY_RATE_AMOUNT"))
                    except Exception as e:
                        errors.append(dict(source_id=p["source_id"],page=p["page_number"],
                             error_type=type(e).__name__,error_message=str(e)[:150]))
        except Exception as e:
            errors.append(dict(source_id=pagedata[0]["source_id"],page="ALL_SELECTED",
                         error_type=type(e).__name__,error_message=str(e)[:150]))
        if i%75==0:
            print("SOURCE_CROSSCHECK_PROGRESS",i,"of",len(groups),"pdfs",
                "pages",count["native_pages_inspected"],"unmatched",len(candidates),flush=True)
    summary=dict(utc=datetime.now(timezone.utc).isoformat(),
       native_text_eligible_pages_total=total_eligible,
       native_text_selected_page_start=start,native_text_selected_page_end=end,
       native_text_selected_pages=len(pages),source_pdf_files_considered=len(groups),
       inspected_pages=count["native_pages_inspected"],
       source_printed_line_arithmetic_evidence=count["source_line_arithmetic_evidence"],
       source_numeric_triple_correlated=count["MACHINE_NUMERIC_TRIPLE_CORROBORATED"],
       source_printed_price_lines_not_matched_to_machine=len(candidates),
       distinct_source_pages_with_unmatched_evidence=len(pages_with_suspects),
       source_open_or_page_read_errors=len(errors),
       document_scan_scope="ONLY pages with PDF-native text >=100 chars; raster-only pages excluded",
       recall_or_accuracy_score=None,
       cannot_infer_all_unmatched_are_confirmed_misses=True,
       independently_human_verified=False,
       live_machine_db_unchanged=True,production_price_db_unchanged=True,
       exclusions="Summary/tax/discount/By Client excluded heuristically; may still require classification",
       csv=str(OUT/("native-source-unmatched-priced-line-evidence"+suffix+".csv")))
    atomic_csv(OUT/("native-source-unmatched-priced-line-evidence"+suffix+".csv"),
               candidates,list(candidates[0]) if candidates else ["source_id"])
    atomic_csv(OUT/("native-source-crosscheck-open-errors"+suffix+".csv"),
               errors,list(errors[0]) if errors else ["source_id"])
    temp=OUT/("native-source-crosscheck-summary"+suffix+".tmp")
    temp.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(OUT/("native-source-crosscheck-summary"+suffix+".json"))
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("--limit",type=int,default=0)
    ap.add_argument("--start",type=int,default=0)
    args=ap.parse_args()
    scan(args.limit,args.start)

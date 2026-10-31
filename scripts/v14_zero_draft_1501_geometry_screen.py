"""V14 quick full-first risk-page OCR geometry audit of 1,501 zero-draft pages.

This is a *second table-layout pass* on the FROZEN primary OCR JSON,
NOT independently recognized text. Every output has explicit provenance.
Only matches Qty, Unit Price, and Amount in ordered columns and the same
baseline, with an arithmetic relation; abstains on nonstandard layouts.
Checkpointed and restartable isolated SQLite, no main DB writes.

Subsequent PP-OCRv6 cell readback is required before source-row acceptance.
"""
from __future__ import annotations
import argparse,csv,hashlib,json,re,sqlite3,sys,time
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
from contextlib import closing

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
QUEUE=QA/"V13-P0-P1-1986-AUTOMATED-IMAGE-QA-WORKQUEUE.csv"
MACHINE=BASE/"machine-drafts.sqlite3"
OUT=QA/"v14-zero-draft-1501-geometry"
OUT.mkdir(exist_ok=True)
DATABASE=OUT/"v14-geometry-checkpoint.sqlite3"

QTY=re.compile(r"^\s*(?:数量|工程量|施工数量|Qty\.?|Quantity|QTY\./|Q'ty)\s*$",re.I)
RATE=re.compile(r"^\s*(?:综合单价|单价|含税单价|不含税单价|Unit[\s._-]*Price|Price[\s._-]*Unit|Rate|Unit[\s._-]*Rate)\s*$",re.I)
AMOUNT=re.compile(r"^\s*(?:合价|金额|合计金额|复价|小计金额|合计价|Amount|Total[\s._-]*Amount|Line[\s._-]*Total|Extension)\s*$",re.I)
NUMBER=re.compile(r"^\s*(?:[¥￥$]\s*)?([+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.\d{1,4})?)\s*$")
def dec(text):
    m=NUMBER.fullmatch(str(text).strip())
    if not m:return None
    try:return Decimal(m.group(1).replace(",",""))
    except InvalidOperation:return None
def key_for(row):
    return row["page_key"]
def load_queue():
    with QUEUE.open("r",encoding="utf-8-sig",newline="") as f:
        allrows=list(csv.DictReader(f))
    return [r for r in allrows if r["recommended_automated_check"]==
      "PP_OCRV6_SOURCE_IMAGE_PRICE_TABLE_CELL_PROPOSAL_AND_PAGE_ROW_COUNT"]
def tokens_from_ocr(data):
    arr=[]
    texts=data.get("rec_texts",[])
    boxes=data.get("rec_boxes",[])
    scores=data.get("rec_scores",[])
    for i,(text,box) in enumerate(zip(texts,boxes)):
        if not isinstance(box,(list,tuple)) or len(box)!=4:continue
        x0,y0,x1,y1=map(float,box)
        if x1<=x0 or y1<=y0:continue
        t=str(text).strip()
        if not t:continue
        arr.append(dict(text=t,x=(x0+x1)/2,y=(y0+y1)/2,
           box=[x0,y0,x1,y1],
           conf=round(float(scores[i]),4) if i<len(scores) else 0,
           token_index=i))
    return arr
def choose_head(headers,name):
    vals=[x for x in headers if x["role"]==name]
    if not vals:return None
    # topmost nearest complete header band is resolved via triple below
    return vals
def find_header_triples(toks):
    heads=[]
    for t in toks:
        n=t["text"]
        role="quantity" if QTY.fullmatch(n) else (
          "rate" if RATE.fullmatch(n) else "amount" if AMOUNT.fullmatch(n) else "")
        if role:heads.append(dict(t,role=role))
    triples=[]
    q=choose_head(heads,"quantity") or []
    p=choose_head(heads,"rate") or []
    a=choose_head(heads,"amount") or []
    for u in q:
        for v in p:
            if v["x"]<u["x"]+24:continue
            for t in a:
                if t["x"]<v["x"]+24:continue
                if max(u["y"],v["y"],t["y"])-min(u["y"],v["y"],t["y"])>37:continue
                triples.append((u,v,t))
    return sorted(triples,key=lambda t:(max(x["y"] for x in t),t[0]["x"]))
def check_page(payload):
    t=tokens_from_ocr(payload)
    header_bands=find_header_triples(t)
    triples=[]
    seen=set()
    if not header_bands:
        return dict(status="NO_COMPLETE_ALIGNED_PRICE_HEADER",
          OCR_tokens=len(t),candidate_count=0,header_bands=0,
          candidate_rows=[])
    for hb,(q_h,p_h,a_h) in enumerate(header_bands):
        y_header=max(z["y"] for z in (q_h,p_h,a_h))
        xq,xp,xa=(z["x"] for z in (q_h,p_h,a_h))
        # exclude more distant source-table columns; seek numeric cells
        qtok=[r for r in t if r["y"]>y_header+20 and abs(r["x"]-xq)<=47
              and dec(r["text"]) is not None]
        ptok=[r for r in t if r["y"]>y_header+20 and abs(r["x"]-xp)<=52
              and dec(r["text"]) is not None]
        atok=[r for r in t if r["y"]>y_header+20 and abs(r["x"]-xa)<=55
              and dec(r["text"]) is not None]
        for amt in atok:
            # Require exactly one numeric box per role on same row;
            # ambiguous split numbers or folded rows abstain.
            y=amt["y"]
            qs=[r for r in qtok if abs(r["y"]-y)<=12]
            ps=[r for r in ptok if abs(r["y"]-y)<=12]
            if len(qs)!=1 or len(ps)!=1:continue
            q,p=qs[0],ps[0]
            if len({q["token_index"],p["token_index"],amt["token_index"]})!=3:continue
            if not (q["x"]+23<p["x"]<amt["x"]-23):continue
            a0,b0,c0=(dec(r["text"]) for r in (q,p,amt))
            if not(a0 and b0 and c0):continue
            if a0<=0 or b0<=0 or c0<=0:continue
            difference=abs(a0*b0-c0)
            tolerance=max(Decimal(".015"),abs(a0)*Decimal(".005")+Decimal(".01"))
            if difference>tolerance:continue
            # Select nearest code and name OCR fragment but do not
            # require those to be complete or authoritative.
            left=[r for r in t if r["x"]<q["x"]-55 and abs(r["y"]-y)<=25]
            left.sort(key=lambda z:(z["x"],z["y"]))
            near=";".join(r["text"][:70] for r in left[:6])
            k=(q["token_index"],p["token_index"],amt["token_index"])
            if k in seen:continue
            seen.add(k)
            evidence=dict(
                row_y=round(y,2),quantity=q["text"],unit_price=p["text"],
                printed_amount=amt["text"],computed_amount=str(a0*b0),
                difference=str(difference),assumed_rate_rounding_upper_bound=str(tolerance),
                numeric_ocr_min_confidence=min(z["conf"] for z in (q,p,amt)),
                numeric_box_json=json.dumps({role:z["box"] for role,z in
                   (("quantity",q),("unit_price",p),("amount",amt))},
                   ensure_ascii=False),
                OCR_nearby_left_text=near,
                header_json=json.dumps({role:{"text":z["text"],"box":z["box"]} for role,z in
                   (("quantity",q_h),("unit_price",p_h),("amount",a_h))},
                   ensure_ascii=False),
                first_OCR_only=True,second_OCR_not_yet_verified=True,
                original_source_visual_not_yet_counted=True)
            triples.append(evidence)
    return dict(status="OCR_ROW_ARITHMETIC_PROPOSALS" if triples else
          "ALIGNED_PRICE_HEADER_WITHOUT_SAFE_ARITHMETIC_ROW",
          OCR_tokens=len(t),candidate_count=len(triples),
          header_bands=len(header_bands),candidate_rows=triples)

def main():
    args=argparse.ArgumentParser()
    args.add_argument("--max-pages",type=int,default=1501)
    a=args.parse_args()
    selected=load_queue()
    if len(selected)!=1501:raise ValueError("Expected 1,501 high-risk zero-draft pages")
    selected_by_key={r["page_key"]:r for r in selected}
    if len(selected_by_key)!=1501:raise ValueError("Duplicate workqueue page key")
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        ocr_data={pk:(path,img,sha,n) for pk,path,img,sha,n in db.execute("""
          SELECT page_key,ocr_json,image_path,source_sha256,draft_count
          FROM machine_page_checkpoint WHERE draft_count=0
        """) if pk in selected_by_key}
    if len(ocr_data)!=1501:raise ValueError("Original checkpoint changed")
    with closing(sqlite3.connect(DATABASE)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS page_checks(
          page_key TEXT PRIMARY KEY,source_id TEXT,page_number INTEGER,
          source_sha TEXT,original_ocr_json_path TEXT,ocr_json_sha TEXT,
          original_source_jpeg TEXT,check_status TEXT,candidate_count INTEGER,
          header_bands INTEGER,first_OCR_tokens INTEGER,
          evidence_json TEXT,checked_utc TEXT
        )""")
        db.commit()
        prior={x[0] for x in db.execute("SELECT page_key FROM page_checks")}
        todo=[r for r in selected if r["page_key"] not in prior]
        print("V14_ZERO_DRAFT_SCOPE",len(selected),"PREVIOUSLY_CHECKED",len(prior),
              "TO_PROCESS_THIS_RUN",min(len(todo),a.max_pages),flush=True)
        counts=Counter()
        for i,r in enumerate(todo[:a.max_pages],1):
            jp,img,sha,drafts=ocr_data[r["page_key"]]
            if sha!=r["source_sha"] or drafts!=0:
                raise ValueError("Frozen checkpoint source/draft mismatch")
            if not jp or not Path(jp).is_file():
                result=dict(status="ORIGINAL_OCR_JSON_MISSING",
                            OCR_tokens=0,candidate_count=0,header_bands=0,candidate_rows=[])
                OCR_sha=""
            else:
                raw=Path(jp).read_bytes()
                OCR_sha=hashlib.sha256(raw).hexdigest()
                try:result=check_page(json.loads(raw))
                except (ValueError,TypeError) as err:
                    result=dict(status="OCR_JSON_UNREADABLE",
                     OCR_tokens=0,candidate_count=0,header_bands=0,
                     candidate_rows=[],error_message=type(err).__name__)
            counts[result["status"]]+=1
            db.execute("""INSERT INTO page_checks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (r["page_key"],r["source_id"],int(r["page"]),sha,jp or "",
               OCR_sha,img or "",result["status"],result["candidate_count"],
               result["header_bands"],result["OCR_tokens"],
               json.dumps(result,ensure_ascii=False,separators=(",",":")),
               datetime.now(timezone.utc).isoformat()))
            if i%25==0:
                db.commit()
                print("V14_GEOMETRY_CHECKPOINT",i,"/",min(len(todo),a.max_pages),
                     "total_ready",len(prior)+i,"new_issue_counts",dict(counts),flush=True)
        db.commit()
        summary=Counter()
        proposals=0
        checked=0
        for status,n,lines in db.execute("SELECT check_status,COUNT(*),SUM(candidate_count) FROM page_checks GROUP BY check_status"):
            summary[status]=n;proposals+=lines or 0;checked+=n
        data=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),
             target_pages=1501,checked_pages=checked,
             source_ocr_format_check_counts=dict(summary),
             OCR_numeric_arithmetic_aligned_proposals=proposals,
             actual_printed_original_PDF_rows_not_exhaustively_counted=True,
             second_PP_OCRv6_independent_recognition_not_yet_done_in_this_phase=True,
             original_PDF_OCR_machine_V9_and_registry_unchanged=True,
             source_image_sha_verification_deferred_to_cell_ocr_phase=True)
        (OUT/"v14-first-pass-1501-summary.json").write_text(
            json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
        print("RESULT",json.dumps(data,ensure_ascii=False),flush=True)
if __name__=="__main__":main()

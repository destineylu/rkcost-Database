"""V16 continuous source-price-row CANDIDATE census from dual OCR page geometry.

Per-page machine evidence match: merges original OCR with genuinely new
independent V6 text regions; links quantity/unit-price/amount column positions
and resolves exact numeric triples against main OCR + V9 source candidates.
Uses V14 previously frozen prior evidence for 1,501 reused pages. Still
not an authoritative complete source PDF printed priced-row count and
CANNOT mark HUMAN_CONFIRMED / true source-recall accuracy as known.
"""
from __future__ import annotations
import argparse,csv,gzip,json,sqlite3,sys,time
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from scripts.v16_corpus_acceptance import DATABASE,MACHINE,OUT,QA,utc,sql,ro
from scripts.v14_zero_draft_1501_geometry_screen import check_page

V9=ROOT/"runtime/registry/v9-human-review/queue.sqlite3"
V14=QA/"v14-zero-draft-1501-geometry/v14-geometry-checkpoint.sqlite3"
V14_MIX=QA/"v14-independent-page-layout-1501/v14-independent-v6-detected-new-priced-row-hypotheses.csv"
EVIDENCE=OUT/"v16-geometric-price-line-hypotheses"
EVIDENCE.mkdir(parents=True,exist_ok=True)
def numeric(s):
    try:
        d=Decimal(str(s).strip().replace(",","").replace("¥","").replace("￥",""))
        return d if d.is_finite() else None
    except (InvalidOperation,ValueError):return None
def price_index():
    lookup=defaultdict(Counter)
    with closing(ro(MACHINE)) as db:
        for sha,page,q,p,amount in db.execute(
           "SELECT source_sha256,page_number,quantity,unit_price,amount FROM machine_row_drafts"):
            a=tuple(numeric(t) for t in (q,p,amount))
            if None not in a:lookup[(sha,int(page))][a]+=1
    with closing(ro(V9)) as db:
        for sha,page,current in db.execute("SELECT source_sha,page,current_json FROM items WHERE category='recovered'"):
            j=json.loads(current)
            a=tuple(numeric(j.get(k)) for k in ("quantity","unit_price","amount"))
            if None not in a:lookup[(sha,int(page))][a]+=1
    return lookup
def csvload(p):
    if not p.is_file():return []
    with p.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def legacy():
    with closing(ro(V14)) as db:
        first={r[0]:json.loads(r[1]) for r in db.execute(
            "SELECT page_key,evidence_json FROM page_checks")}
    new=defaultdict(list)
    for r in csvload(V14_MIX):
        new[(r["source_sha256"],int(r["page"]))].append(r)
    return first,new
def batch():
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-pages",type=int,default=600)
    ap.add_argument("--max-minutes",type=float,default=5.0)
    args=ap.parse_args()
    lookup=price_index()
    first,second=legacy()
    with closing(sqlite3.connect(DATABASE)) as db:
        sql(db)
        db.execute("""CREATE TABLE IF NOT EXISTS source_page_row_screen(
            page_key TEXT PRIMARY KEY, source_sha TEXT NOT NULL,source_id TEXT NOT NULL,
            page INTEGER NOT NULL,machine_drafts INTEGER NOT NULL,
            v6_existing_text_added INTEGER NOT NULL,
            arithmetic_compatible_table_rows INTEGER NOT NULL,
            unmatched_hypothetical_price_rows INTEGER NOT NULL,
            needs_original_printed_row_census INTEGER NOT NULL,
            source_rows_considered_verified INTEGER NOT NULL DEFAULT 0,
            evidence_json_gzip TEXT NOT NULL, status TEXT NOT NULL,
            checked_utc TEXT NOT NULL
        )""")
        db.commit()
        todo=db.execute("""SELECT page_key,source_sha,source_id,page,original_drafts,
                   original_ocr_json,independent_det_status,
                   independent_detection_evidence_file
            FROM pages WHERE independent_det_status IN ('DONE_REUSED_V14','DONE_V16')
            AND independent_rec_status IN ('DONE_REUSED_V14','DONE_V16')
            AND page_key NOT IN (SELECT page_key FROM source_page_row_screen)
            ORDER BY CASE risk WHEN 'P0' THEN 0 WHEN 'P1' THEN 1
              WHEN 'P2' THEN 2 ELSE 3 END,source_id,page LIMIT ?""",
            (args.max_pages,)).fetchall()
        print("V16_PAGE_PRICE_ROW_RECONCILIATION_TODO",len(todo),flush=True)
        timer=time.monotonic();counts=Counter()
        for pos,(pagekey,sha,sid,page,n_drafts,ocrpath,det_state,sourcefile) in enumerate(todo,1):
            if time.monotonic()-timer>args.max_minutes*60:break
            try:
                if det_state=="DONE_REUSED_V14":
                    original=first.get(pagekey,{})
                    proposals=list(original.get("candidate_rows",[]))
                    for x in second.get((sha,int(page)),[]):
                        proposals.append(dict(quantity=x["proposed_quantity"],
                            unit_price=x["proposed_unit_price"],
                            printed_amount=x["proposed_amount"],
                            numeric_box_json=x["same_row_numeric_boxes"],
                            source="V14_INDEPENDENT_V6_NEW_TEXT_REGION"))
                    newly=len(second.get((sha,int(page)),[]))
                else:
                    original=json.loads(Path(ocrpath).read_text("utf8")) if ocrpath and Path(ocrpath).is_file() else {}
                    texts=list(original.get("rec_texts",[]))
                    boxes=list(original.get("rec_boxes",[]))
                    scores=list(original.get("rec_scores",[]))
                    cells=db.execute("""SELECT bbox_json,ocrv6_text,ocrv6_score
                          FROM independent_recognized_regions WHERE page_key=?
                          ORDER BY region_index""",(pagekey,)).fetchall()
                    newly=0
                    for box,content,conf in cells:
                        if conf<.80 or not content:continue
                        texts.append(content);boxes.append(json.loads(box));scores.append(conf)
                        newly+=1
                    original["rec_texts"]=texts;original["rec_boxes"]=boxes;original["rec_scores"]=scores
                    proposals=check_page(original)["candidate_rows"]
                current=lookup[(sha,int(page))].copy()
                novel=[]
                for p in proposals:
                    a=(numeric(p["quantity"]),numeric(p["unit_price"]),
                       numeric(p["printed_amount"]))
                    if None in a:continue
                    if current[a]>0:current[a]-=1
                    else:novel.append(p)
                state="POTENTIAL_SOURCE_ROW_NUMERIC_GAP" if novel else (
                      "SOURCE_PAGE_NUMERIC_TRIPLES_RECONCILED_MACHINE_ONLY" if proposals else
                      "NO_THREE_COLUMN_PRICE_ROW_EVIDENCE_NOT_NONPRICE_PROOF")
                data=dict(version="V16_GEOMETRIC_PRICE_ROW_MACHINE_SAFETY_AUDIT_01",
                     source_sha256=sha,source_id=sid,page=page,
                     machine_rows=n_drafts,independent_new_text_units=newly,
                     source_three_column_price_numeric_hypotheses=len(proposals),
                     candidate_numeric_triples_not_in_machine_or_V9=len(novel),
                     row_candidates=novel[:250],
                     not_all_source_price_rows_certain=True,
                     original_critical_name_unit_tax_scope_not_verified=True,
                     cannot_publish_prices=True)
                out=EVIDENCE/(sha[:24]+"-p"+str(page).zfill(5)+".json.gz")
                temp=out.with_suffix(".tmp")
                with gzip.open(temp,"wt",encoding="utf8") as f:json.dump(data,f,ensure_ascii=False,separators=(",",":"))
                temp.replace(out)
                db.execute("""INSERT INTO source_page_row_screen VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (pagekey,sha,sid,page,n_drafts,newly,len(proposals),len(novel),
                    1,0,str(out),state,utc()))
                counts[state]+=1
            except Exception as e:
                counts["PAGE_ROW_RECONCILIATION_BLOCKED"]+=1
                print("V16_MACHINE_ROW_CENSUS_ERROR",sid,page,type(e).__name__,str(e)[:120],flush=True)
                db.execute("""INSERT OR REPLACE INTO source_page_row_screen
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (pagekey,sha,sid,page,n_drafts,0,0,0,1,0,"",
                    "ROW_RECONCILIATION_BLOCKED_NEEDS_RETRY",utc()))
            db.commit()
            if pos%100==0:print("V16_MACHINE_SOURCE_ROW_CENSUS",pos,"/",len(todo),
                             dict(counts),flush=True)
        summary=dict(utc=utc(),
            scanned=db.execute("SELECT count(*) FROM source_page_row_screen").fetchone()[0],
            status=dict(db.execute(
              "SELECT status,count(*) FROM source_page_row_screen GROUP BY status").fetchall()),
            priced_source_line_full_recall_not_established=True,
            source_business_price_publications=0)
        (OUT/"V16-SOURCE-LINE-NUMERIC-CANDIDATE-QA-STATUS.json").write_text(
            json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(summary,ensure_ascii=False),flush=True)
if __name__=="__main__":batch()

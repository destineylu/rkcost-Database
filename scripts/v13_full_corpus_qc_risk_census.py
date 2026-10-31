"""V13 full-corpus, *non-certifying* risk census and small review sampling plan.

Every one of the frozen 14,265 page checkpoints is inspected for status,
rows, OCR price-table signals, title, known missing-price cohorts, and
known exception provenance. Never modifies machine OCR or formal prices.
The outcome is a work queue, NOT a statement that source PDF accuracy is
certified, and sampling is not independent expert audit.
"""
from __future__ import annotations
import csv,json,sqlite3,re,hashlib
from pathlib import Path
from collections import defaultdict,Counter
from contextlib import closing
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
DB=BASE/"machine-drafts.sqlite3"
TITLE=re.compile("清单|预算|结算|造价|工程量|报价|计价|综合单价|采购明细|BOQ|quotation|unit.price|价格",re.I)
QTY=re.compile("工程量|数量|计量|qty|quantity",re.I)
RATE=re.compile("综合单价|不含税单价|含税单价|单价|unit\\s*price|price|rate",re.I)
AMOUNT=re.compile("合价|总价|金额|总金额|总计|amt|amount|total",re.I)
NUM=re.compile(r"^\s*(?:[￥¥]\s*)?(?:\d{1,3}(?:,\d{3})+|\d{1,10})(?:\.\d{1,4})?\s*$")
DRAWING=re.compile("设计图|结构图|平面图|大样图|施工图|布置图|系统图|竣工图|示意图|图例",re.I)
def csvload(p):
    if not p.is_file():return []
    with p.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def csvwrite(path,rows):
    if not rows:raise ValueError("Empty corpus risk register")
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        wr=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        wr.writeheader();wr.writerows(rows)
    temp.replace(path)
def choose_by_strata(rows,budget):
    # Deterministic, source-diverse audit candidates—not probability
    # certificates. One stage of finite-population source-page selection.
    buckets=defaultdict(list)
    for r in rows:buckets[r["risk_tier"]].append(r)
    # Allocate by severity and reduce duplicate source PDFs. This list
    # is a *targeted* quality pilot, not a representative random sample.
    weights={"P0":.40,"P1":.28,"P2":.20,"P3":.12}
    selected=[];selected_keys=set();picked_docs=set()
    for tier,weight in weights.items():
        options=sorted(buckets[tier],key=lambda r:hashlib.sha256(
           (r["source_sha"]+":"+str(r["page"])+":V13_RISK_PILOT").encode()).hexdigest())
        k=min(len(options),round(budget*weight))
        for single_doc_only in (True,False):
            for r in options:
                if len([x for x in selected if x["risk_tier"]==tier])>=k:break
                key=(r["source_sha"],r["page"])
                if key in selected_keys or (single_doc_only and r["source_sha"] in picked_docs):continue
                selected.append(r);selected_keys.add(key);picked_docs.add(r["source_sha"])
    if len(selected)<budget:
        for r in sorted(rows,key=lambda a:a["risk_tier"]+hashlib.sha256(
                (a["source_sha"]+":"+str(a["page"])).encode()).hexdigest()):
            if len(selected)>=budget:break
            key=(r["source_sha"],r["page"])
            if key not in selected_keys:
                selected.append(r);selected_keys.add(key)
    return selected[:budget]
def run():
    zero=csvload(QA/"zero-draft-pages-to-triage.csv")
    zero_risk={(r["source_sha"],int(r["page"])):r["risk"] for r in zero}
    v11=csvload(QA/"V11-PRICE-NAMED-ZERO-DRAFT-OCR-SCREEN.csv")
    v11_risk={(r["source_sha"],int(r["page"])):r["risk"] for r in v11}
    strict=csvload(QA/"V11-900-ORIGINAL-IMAGE-BOQ-ROW-EVIDENCE.csv")
    strict_pages=Counter((r["source_sha256"],int(r["source_pdf_page"])) for r in strict)
    v12=csvload(QA/"V12-900-NAME-UNIT-RECONCILIATION.csv")
    v12_staged=Counter((r["source_sha256"],int(r["source_pdf_page"])) for r in v12
       if r["staging_ready_MACHINE_ONLY"]=="TRUE" and len(r["printed_item_code"])==12)
    v12_held=Counter((r["source_sha256"],int(r["source_pdf_page"])) for r in v12
       if not (r["staging_ready_MACHINE_ONLY"]=="TRUE" and len(r["printed_item_code"])==12))
    errs=csvload(QA/"V11-252-AMOUNT-FACTOR-AND-ROUNDING-TRIAGE.csv")
    arithmetic_exceptions=Counter((r["source_sha256"],int(r["source_pdf_page"])) for r in errs)
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        data=list(db.execute("""
           SELECT c.source_id,c.page_number,c.page_key,c.source_sha256,d.source_path,
                  c.status,c.method,c.native_text_chars,c.draft_count,
                  c.image_path,c.ocr_json
           FROM machine_page_checkpoint c JOIN source_documents d
           ON d.sha=c.source_sha256
           ORDER BY c.source_id,c.page_number
        """))
        rows_by_page=defaultdict(list)
        for pk,item,feat,unit,q,price,a,astat in db.execute("""
           SELECT page_key,item_name,project_feature,unit,quantity,unit_price,amount,arithmetic_status
           FROM machine_row_drafts
        """):
            rows_by_page[pk].append((item,feat,unit,q,price,a,astat))
        docs=db.execute("select count(*) from source_documents").fetchone()[0]
    if len(data)!=14265 or docs!=1349:raise ValueError("Frozen full-corpus baseline changed")
    allpages=[];reason=Counter();ocr_missing=0
    for i,(sid,page,pagekey,sha,path,status,method,native,draft_count,img,jsonpath) in enumerate(data,1):
        key=(sha,int(page));rowlist=rows_by_page.get(pagekey,[])
        if len(rowlist)!=draft_count:raise ValueError("Checkpoint-vs-row count divergence "+pagekey)
        nonempty=sum(1 for r in rowlist if all(str(z or "").strip()
                                               for z in (r[0],r[2],r[3],r[4],r[5])))
        missing_count=len(rowlist)-nonempty
        headQ=headP=headA=False;many_money=0;ocr_tokens=0
        if jsonpath and Path(jsonpath).is_file():
            try:
                o=json.loads(Path(jsonpath).read_text("utf8"))
                toks=[str(x) for x in o.get("rec_texts",[]) if isinstance(x,str)]
                ocr_tokens=len(toks)
                headQ=any(QTY.search(t) for t in toks)
                headP=any(RATE.search(t) for t in toks)
                headA=any(AMOUNT.search(t) for t in toks)
                many_money=sum(NUM.fullmatch(t.strip()) is not None for t in toks)
            except (OSError,ValueError,TypeError):
                ocr_missing+=1
        else:
            ocr_missing+=1
        title=Path(path).name
        title_hint=bool(TITLE.search(title))
        draw_hint=bool(DRAWING.search(title)) or str(method or "")=="PREOCR_SKIP_DRAWING_V1"
        source_evidence=v12_held[key]+v12_staged[key]+strict_pages[key]
        numeric_risk=bool(headQ and headP and headA and many_money>=5)
        numeric_secondary=bool(headP and headA and many_money>=5)
        if status=="ERROR":
            tier="P0";why="MACHINE_ERROR_REQUIRES_SEPARATE_SOURCE_PAGE_DECISION"
        elif v12_held[key]:
            tier="P0";why="V12_INDEPENDENT_OCR_PENDING_SOURCE_PROOF"
        elif draft_count==0 and numeric_risk:
            tier="P0";why="ZERO_MACHINE_ROWS_OCR_QTY_RATE_AMOUNT_HEADERS_NUMERIC"
        elif draft_count==0 and strict_pages[key]:
            tier="P0";why="ZERO_MACHINE_ROWS_STRICT_BOQ_LINE_EVIDENCE"
        elif arithmetic_exceptions[key]:
            tier="P1";why="MACHINE_AMOUNT_EXCEPTION"
        elif draft_count==0 and numeric_secondary and many_money>=12:
            tier="P1";why="ZERO_DRAFT_PRICE_AMOUNT_HEADERS_MANY_NUMBERS"
        elif missing_count>0 and draft_count>0:
            tier="P1";why="MACHINE_ROWS_MISSING_REQUIRED_FIELDS"
        elif draft_count==0 and title_hint and (numeric_secondary or many_money>=12):
            tier="P1";why="PRICE_FILENAME_ZERO_DRAFT_NUMERIC_OR_RATE_SIGNAL"
        elif draft_count==0 and title_hint:
            tier="P2";why="PRICE_FILENAME_WITH_ZERO_DRAFT_WEAK_OR_MISSING_TABLE_EVIDENCE"
        elif draft_count>0:
            tier="P2";why="MACHINE_DRAFT_REQUIRES_FIELD_SOURCE_ACCURACY_AUDIT"
        elif draft_count==0 and (headP or headA) and many_money>=5:
            tier="P2";why="ZERO_DRAFT_HAS_SOME_PRICE_SIGNALS"
        else:
            tier="P3";why="ZERO_DRAFT_NO_STRONG_PRICE_OCR_PROOF_NOT_CERTIFIED"
        reason[why]+=1
        allpages.append(dict(source_id=sid,page=int(page),page_key=pagekey,source_sha=sha,
            source_file=path,status=status,method=method or "",
            original_machine_rows=draft_count,
            machine_rows_complete_basic_fields=nonempty,
            machine_rows_missing_basic_fields=missing_count,
            amount_exception_machine_rows=arithmetic_exceptions[key],
            V11_independent_geometric_OCR_row_proposals=strict_pages[key],
            V12_staged_OCR_only=v12_staged[key],V12_held_not_staged=v12_held[key],
            old_page_risk=zero_risk.get(key,""),
            V11_price_filename_OCR_risk=v11_risk.get(key,""),
            OCR_recognized_tokens=ocr_tokens,OCR_numeric_tokens=many_money,
            OCR_qty_header_detected=str(headQ).upper(),OCR_rate_header_detected=str(headP).upper(),
            OCR_amount_header_detected=str(headA).upper(),
            source_filename_price_hint=str(title_hint).upper(),
            source_filename_drawing_hint=str(draw_hint).upper(),
            original_pdf_native_chars=native or 0,
            risk_tier=tier,risk_reason=why,
            all_original_PDF_printed_rows_verified=False,
            independent_original_picture_visual_source_census_done=False,
            source_business_contract_applicability_unverified=True))
        if i%2500==0:print("FULL_CORPUS_OCR_SIGNAL_SCAN",i,"/",len(data),flush=True)
    csvwrite(QA/"V13-FULL-14265-SOURCE-PAGE-QC-RISK-REGISTER.csv",allpages)
    first=choose_by_strata(allpages,48)
    for r in first:r["human_sampling_pilot_is_targeted_not_probability_certified"]=True
    csvwrite(QA/"V13-FIRST-48-SOURCE-PAGES-NEED_EVIDENCE.csv",first)
    counts=Counter(r["risk_tier"] for r in allpages)
    stats=dict(utc=datetime.now(timezone.utc).isoformat(),
       all_machine_pages=len(allpages),source_pdfs=docs,
       existing_machine_drafts=sum(r["original_machine_rows"] for r in allpages),
       existing_machine_0_row_pages=sum(r["original_machine_rows"]==0 for r in allpages),
       existing_error_pages=sum(r["status"]=="ERROR" for r in allpages),
       page_risk_tier_counts=dict(counts),reason_counts=dict(reason),
       pages_requiring_source_visual_decision_before_final_acceptance=len(allpages),
       high_priority_page_triage_count=counts["P0"]+counts["P1"],
       OCR_json_unavailable_or_garbled=ocr_missing,
       V12_staged_OCR_only=sum(r["V12_staged_OCR_only"] for r in allpages),
       V12_held_OCR_only=sum(r["V12_held_not_staged"] for r in allpages),
       first_48_targeted_source_pages_only_for_early_failure_analysis=True,
       first_48_NOT_certifying_99_percent_correctness=True,
       duplicate_and_sum_source_arithmetic_not_equal_to_true_source_value_accuracy=True,
       source_page_complete_price_line_recall_not_measured=True,
       original_machine_and_V9_unmodified=True,price_publications_this_job=0)
    (QA/"V13-FULL-CORPUS-RISK-CENSUS-SUMMARY.json").write_text(json.dumps(stats,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(stats,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

"""V16 triage of source-page numeric row candidates against existing machine/V9 rows.

Reads the frozen source machine DB, V9 review queue and V16 QA ledger only.
Writes separate reports in v16-full-source-acceptance. Never changes prices,
approval states, V9 rows, original OCR, or the official Registry.
"""
from __future__ import annotations
import csv,gzip,json,re,sqlite3,unicodedata
from collections import Counter,defaultdict
from contextlib import closing
from decimal import Decimal,InvalidOperation
from difflib import SequenceMatcher
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
MACHINE=BASE/"machine-drafts.sqlite3"
V9=ROOT/"runtime/registry/v9-human-review/queue.sqlite3"
OUT=BASE/"v16-full-source-acceptance"
DB=OUT/"v16-all-1349-source-ledger.sqlite3"
DEST=OUT/"v16-row-candidate-triage"
DEST.mkdir(parents=True,exist_ok=True)

def dec(x):
    try:
        if x is None or str(x).strip()=="":return None
        z=Decimal(str(x).replace(",","").replace("￥","").replace("¥","").strip())
        return z if z.is_finite() else None
    except (InvalidOperation,ValueError):return None

def norm(x):
    s=unicodedata.normalize("NFKC",str(x or "")).lower()
    return "".join(c for c in s if c.isalnum() or "\u4e00"<=c<="\u9fff")

def name_similarity(name,parts,fulltext):
    n=norm(name)
    if not n:return 0.0
    best=0.0
    for part in list(parts)+[fulltext]:
        p=norm(part)
        if not p:continue
        if n==p:return 1.0
        if len(n)>=3 and n in p:return max(best,min(1.0,len(n)/max(1,len(p))*.25+.75))
        if len(p)>=3 and p in n:return max(best,min(1.0,len(p)/max(1,len(n))*.25+.75))
        best=max(best,SequenceMatcher(None,n,p).ratio())
    return round(best,4)

def load_detection_json(path):
    if not path or not Path(path).is_file():return {}
    try:
        if str(path).lower().endswith(".gz"):
            with gzip.open(path,"rt",encoding="utf8") as f:return json.load(f)
        return json.loads(Path(path).read_text("utf8"))
    except Exception:return {}

def resolve_raster(meta,sha,page):
    proof=load_detection_json(meta.get("det_evidence",""))
    for key in ("rendered_raster_path","source_ocr_jpg_path","original_machine_jpeg_path","image_path"):
        value=proof.get(key)
        if value and Path(value).is_file():return str(Path(value))
    original=meta.get("original_raster","")
    if original and Path(original).is_file():return str(Path(original))
    # The repository's raster convention is accepted only if the exact file
    # exists. Numeric crop OCR later verifies it against the frozen SHA256.
    candidate=BASE/"rendered"/(sha[:20]+"-p"+str(int(page)).zfill(5)+".jpg")
    if candidate.is_file():return str(candidate)
    return ""

def item_hint(context):
    parts=[x.strip() for x in str(context or "").split(";") if x.strip()]
    for raw in parts:
        s=raw.strip()
        if re.fullmatch(r"[\d.\-_/]+",s):continue
        if re.fullmatch(r"[A-Za-z0-9_-]{4,}",s):continue
        s=re.sub(r"^\s*(?:\d+[.)、:]?\s*)","",s)
        s=re.sub(r"^\s*(?:名称|项目名称|名称及规格|规格型号)\s*[:：]\s*","",s)
        s=re.sub(r"^\s*\d{6,}[| ]*","",s)
        if any("\u4e00"<=c<="\u9fff" for c in s) and len(norm(s))>=2:
            if not re.match(r"^(?:安装方式|品牌|型号|位置|规格|参数|技术要求|说明|特征)[:：]",s):
                return s[:120]
    return "名称待原图确认"

def load_machine_rows():
    rows=defaultdict(list)
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        for sid,page,sha,name,unit,q,p,a,evidence in db.execute("""
            SELECT source_id,page_number,source_sha256,item_name,unit,quantity,unit_price,amount,evidence_json
            FROM machine_row_drafts
        """):
            try:j=json.loads(evidence or "{}")
            except Exception:j={}
            cells=j.get("cells") or []
            roles={int(k):v for k,v in (j.get("column_roles") or {}).items() if str(k).isdigit()}
            binding=j.get("column_binding") or {}
            try:bq=int(binding["quantity"])
            except Exception:bq=None
            try:bp=int(binding["unit_price"])
            except Exception:bp=None
            try:ba=int(binding["amount"])
            except Exception:ba=None
            qvals=[]
            for ix,role in roles.items():
                if role=="quantity" and ix<len(cells):
                    qvals.append((ix,dec(cells[ix])))
            if not qvals and dec(q) is not None:qvals=[(bq,dec(q))]
            pairs=[]
            for ix,role in roles.items():
                if role not in ("unit_price","rate") or roles.get(ix+1)!="amount" or ix+1>=len(cells):continue
                prevq=[(qi,qv) for qi,qv in qvals if qi is not None and qi<ix]
                qi,qv=max(prevq,key=lambda z:z[0]) if prevq else (bq,dec(q))
                isprimary=(ix==bp and ix+1==ba)
                pairs.append(dict(index=ix,quantity_index=qi,quantity=qv,
                                  unit_price=dec(cells[ix]),amount=dec(cells[ix+1]),
                                  primary=isprimary))
            rows[(sid,int(page))].append(dict(
                kind="MACHINE_ROW",source_sha=sha,name=str(name or ""),unit=str(unit or ""),
                quantity=dec(q),unit_price=dec(p),amount=dec(a),qvals=qvals,pairs=pairs,
                cells=cells,roles=roles,binding=binding))
    return rows

def load_v9_rows():
    rows=defaultdict(list)
    with closing(sqlite3.connect("file:"+V9.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        for sid,page,sha,current in db.execute("""
            SELECT source_id,page,source_sha,current_json FROM items WHERE category='recovered'
        """):
            try:j=json.loads(current)
            except Exception:continue
            rows[(sid,int(page))].append(dict(
                kind="V9_RECOVERED_ROW",source_sha=sha,
                name=str(j.get("item_name") or j.get("name") or ""),
                unit=str(j.get("unit") or ""),
                quantity=dec(j.get("quantity")),unit_price=dec(j.get("unit_price")),
                amount=dec(j.get("amount")),qvals=[],pairs=[],cells=[],roles={},binding={}))
    return rows

def classify(candidate,existing):
    context=str(candidate.get("OCR_nearby_left_text") or "")
    parts=[x.strip() for x in context.split(";") if x.strip()]
    hint=item_hint(context)
    q,p,a=dec(candidate.get("quantity")),dec(candidate.get("unit_price")),dec(candidate.get("printed_amount"))
    best=(0.0,None)
    qmatches=[]
    nameqty=[]
    primary_matches=[]
    alt_matches=[]
    for row in existing:
        sim=name_similarity(row["name"],parts,context)
        if sim>best[0]:best=(sim,row)
        qvals=[v for _,v in row["qvals"] if v is not None]
        if row["quantity"] is not None:qvals.append(row["quantity"])
        qmatch=q is not None and q in qvals
        if qmatch:qmatches.append((sim,row))
        if sim>=.72 and qmatch:nameqty.append((sim,row))
        if row["kind"]=="V9_RECOVERED_ROW":
            if sim>=.72 and qmatch and row["unit_price"]==p and row["amount"]==a:
                primary_matches.append((sim,row,"V9_EXACT"))
            continue
        if sim>=.72 and qmatch and row["quantity"]==q and row["unit_price"]==p and row["amount"]==a:
            primary_matches.append((sim,row,"MACHINE_PRIMARY_FIELDS"))
        for pair in row["pairs"]:
            if sim<.72 or pair["quantity"]!=q or pair["unit_price"]!=p or pair["amount"]!=a:continue
            if pair["primary"]:
                primary_matches.append((sim,row,"MACHINE_PRIMARY_COLUMN"))
            else:
                alt_matches.append((sim,row,pair))
    if primary_matches:
        sim,row,why=max(primary_matches,key=lambda x:x[0])
        category="DUPLICATE_PRIMARY_OR_DUPLICATE_HEADER"
        matched_name=row["name"];matched_kind=row["kind"]
        matched_column="primary"
        match_score=sim
        note="候选量价与现有主字段一致；优先视为重复表头/重复行，不作为新增漏提明细"
    elif alt_matches:
        sim,row,pair=max(alt_matches,key=lambda x:x[0])
        category="OTHER_PRICE_OR_ADJUSTMENT_COLUMN_SAME_ITEM"
        matched_name=row["name"];matched_kind=row["kind"]
        matched_column="column_"+str(pair["index"])
        match_score=sim
        note="同一项目、数量与其他价格/调整列吻合；先从新增项目漏提队列分开，列语义仍需确认"
    elif nameqty:
        sim,row=max(nameqty,key=lambda x:x[0])
        category="SAME_ITEM_AND_QUANTITY_DIFFERENT_PRICE"
        matched_name=row["name"];matched_kind=row["kind"];matched_column=""
        match_score=sim
        note="项目名称与数量可对齐，但单价/合价不同；需对照原图确认列归属、修订价或OCR差异"
    elif best[0]>=.72:
        sim,row=best
        category="SAME_ITEM_NAME_DIFFERENT_QUANTITY"
        matched_name=row["name"];matched_kind=row["kind"];matched_column=""
        match_score=sim
        note="项目名称近似但数量未对齐；可能是分项/计量差异或OCR误读"
    elif best[0]>=.50:
        category="POSSIBLE_ITEM_NAME_MATCH"
        matched_name=best[1]["name"] if best[1] else ""
        matched_kind=best[1]["kind"] if best[1] else ""
        matched_column=""
        match_score=best[0]
        note="有弱名称相似线索，不能自动判定重复或漏提"
    elif qmatches:
        sim,row=max(qmatches,key=lambda x:x[0])
        category="QUANTITY_MATCH_DIFFERENT_ITEM"
        matched_name=row["name"];matched_kind=row["kind"];matched_column=""
        match_score=sim
        note="数量与已有行相同但名称不匹配；不按数量单独去重"
    else:
        category="NO_EXISTING_ROW_MATCH_POSSIBLE_NEW_LINE"
        matched_name=best[1]["name"] if best[1] else ""
        matched_kind=best[1]["kind"] if best[1] else ""
        matched_column=""
        match_score=best[0]
        note="未找到可靠的同名/同数量现有行；优先作为潜在漏提或列错绑线索"
    return dict(item_hint=hint,best_existing_name=matched_name,
        best_existing_kind=matched_kind,name_match_score=round(match_score,4),
        match_category=category,matched_column=matched_column,triage_reason=note,
        amount_decimal=a,quantity_decimal=q,unit_price_decimal=p)

def main():
    machine=load_machine_rows()
    v9=load_v9_rows()
    combined=defaultdict(list)
    for k,v in machine.items():combined[k].extend(v)
    for k,v in v9.items():combined[k].extend(v)
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        pages={r[0]:dict(source_sha=r[1],source_id=r[2],page=r[3],risk=r[4],
                         original_drafts=r[5],issue_reason=r[6],
                         original_raster=r[7],image_origin=r[8],raster_sha=r[9],
                         det_evidence=r[10],rec_count=r[11],det_status=r[12],rec_status=r[13])
            for r in db.execute("""SELECT page_key,source_sha,source_id,page,risk,
              original_drafts,machine_issue_reason,original_raster,independent_image_origin,
              independent_raster_sha,independent_detection_evidence_file,
              independent_recognized_count,independent_det_status,independent_rec_status
              FROM pages""")}
        screens=db.execute("""SELECT page_key,source_sha,source_id,page,
            machine_drafts,unmatched_hypothetical_price_rows,evidence_json_gzip,status
            FROM source_page_row_screen WHERE unmatched_hypothetical_price_rows>0
            ORDER BY source_id,page""").fetchall()
        total_screen=db.execute("SELECT count(*) FROM source_page_row_screen").fetchone()[0]
    candidates=[]
    for pagekey,sha,sid,page,machine_drafts,declared_n,evidence_path,screen_status in screens:
        meta=pages.get(pagekey,{})
        with gzip.open(evidence_path,"rt",encoding="utf8") as f:evidence=json.load(f)
        raster_path=resolve_raster(meta,sha,page)
        for idx,c in enumerate(evidence.get("row_candidates",[]),1):
            triage=classify(c,combined.get((sid,int(page)),[]))
            amount=triage["amount_decimal"]
            diff=dec(c.get("difference"))
            bound=dec(c.get("assumed_rate_rounding_upper_bound"))
            confidence=float(c.get("numeric_ocr_min_confidence") or 0)
            arithmetic="MACHINE_ARITHMETIC_WITHIN_TOLERANCE" if diff is not None and bound is not None and diff<=bound else "MACHINE_ARITHMETIC_NEEDS_RECHECK"
            auto_class=triage["match_category"] in {
                "DUPLICATE_PRIMARY_OR_DUPLICATE_HEADER",
                "OTHER_PRICE_OR_ADJUSTMENT_COLUMN_SAME_ITEM"}
            if auto_class:priority="P3_AUTO_TRIAGED_NOT_A_CONFIRMED_MISSING_LINE"
            elif (amount is not None and abs(amount)>=Decimal("10000")) or meta.get("risk")=="P0":
                priority="P0_HIGH_PRIORITY_SOURCE_CHECK"
            elif (amount is not None and abs(amount)>=Decimal("1000")) or meta.get("risk")=="P1":
                priority="P1_HIGH_VALUE_SOURCE_CHECK"
            elif amount is not None and abs(amount)>=Decimal("100"):
                priority="P2_STANDARD_SOURCE_CHECK"
            else:priority="P3_LOWER_VALUE_SOURCE_CHECK"
            context=str(c.get("OCR_nearby_left_text") or "")
            key=f"{sha}:{page}:{idx}:{c.get('row_y')}:{c.get('quantity')}:{c.get('unit_price')}:{c.get('printed_amount')}"
            candidates.append(dict(
                candidate_id=key,source_id=sid,source_sha256=sha,page=int(page),
                page_risk=meta.get("risk",""),machine_drafts=machine_drafts,
                machine_issue_reason=meta.get("issue_reason",""),
                candidate_index=idx,row_y=c.get("row_y"),
                item_hint=triage["item_hint"],nearby_ocr_text=context,
                quantity=c.get("quantity"),unit_price=c.get("unit_price"),
                printed_amount=c.get("printed_amount"),computed_amount=c.get("computed_amount"),
                arithmetic_difference=c.get("difference"),
                rounding_tolerance=c.get("assumed_rate_rounding_upper_bound"),
                arithmetic_check=arithmetic,ocr_min_confidence=confidence,
                header_json=c.get("header_json",""),numeric_box_json=c.get("numeric_box_json",""),
                match_category=triage["match_category"],best_existing_name=triage["best_existing_name"],
                best_existing_kind=triage["best_existing_kind"],name_match_score=triage["name_match_score"],
                matched_price_column=triage["matched_column"],triage_reason=triage["triage_reason"],
                priority=priority,auto_triaged=auto_class,
                original_source_visual_verified=False,source_price_row_truth_verified=False,
                source_pdf_path="",source_raster_path=raster_path,
                independent_image_origin=meta.get("image_origin",""),
                independent_raster_sha=meta.get("raster_sha",""),
                independent_detection_evidence=meta.get("det_evidence",""),
                candidate_evidence_gzip=evidence_path,
                old_evidence_flags_corrected_in_this_report=True,
                independent_v6_text_readback_completed=True,
                source_row_recall_still_unproven=True))
    candidates.sort(key=lambda x:(
        0 if x["priority"].startswith("P0") else 1 if x["priority"].startswith("P1") else 2 if x["priority"].startswith("P2") else 3,
        -abs(dec(x["printed_amount"]) or Decimal("0")),
        -x["name_match_score"],x["source_id"],x["page"],float(x["row_y"] or 0)))
    source_paths={}
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        source_paths={sha:path for sha,path in db.execute("SELECT sha,source_path FROM source_documents")}
    for row in candidates:row["source_pdf_path"]=source_paths.get(row["source_sha256"],"")
    fields=list(candidates[0].keys()) if candidates else []
    def write_csv(path,records,cols=fields):
        with path.open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.DictWriter(f,fieldnames=cols,extrasaction="ignore");w.writeheader()
            for r in records:
                w.writerow({k:(str(v) if isinstance(v,Decimal) else v) for k,v in r.items()})
    allpath=DEST/"V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv"
    write_csv(allpath,candidates)
    unresolved=[r for r in candidates if not r["auto_triaged"]]
    write_csv(DEST/"V16-UNRESOLVED-PRICE-ROW-REVIEW-QUEUE.csv",unresolved)
    write_csv(DEST/"V16-TOP-100-UNRESOLVED-PRICE-ROW-CANDIDATES.csv",unresolved[:100])
    write_csv(DEST/"V16-ALTERNATE-PRICE-OR-ADJUSTMENT-COLUMNS.csv",
        [r for r in candidates if r["match_category"]=="OTHER_PRICE_OR_ADJUSTMENT_COLUMN_SAME_ITEM"])
    write_csv(DEST/"V16-DUPLICATE-PRIMARY-ROW-HYPOTHESES.csv",
        [r for r in candidates if r["match_category"]=="DUPLICATE_PRIMARY_OR_DUPLICATE_HEADER"])
    page_groups=defaultdict(list)
    for r in candidates:page_groups[(r["source_id"],r["page"])].append(r)
    page_rows=[]
    for (sid,page),items in page_groups.items():
        unresolved_rows=[x for x in items if not x["auto_triaged"]]
        amounts=[abs(dec(x["printed_amount"]) or Decimal("0")) for x in items]
        cats=Counter(x["match_category"] for x in items)
        page_rows.append(dict(source_id=sid,page=page,candidate_rows=len(items),
            unresolved_candidates=len(unresolved_rows),
            max_candidate_amount=str(max(amounts)) if amounts else "",
            sum_candidate_amount_not_source_total=str(sum(amounts,Decimal("0"))),
            page_risk=items[0]["page_risk"],machine_drafts=items[0]["machine_drafts"],
            categories=json.dumps(dict(cats),ensure_ascii=False),
            source_price_truth_verified=False))
    page_rows.sort(key=lambda x:(-x["unresolved_candidates"],-float(dec(x["max_candidate_amount"]) or 0),x["source_id"],x["page"]))
    write_csv(DEST/"V16-473-PAGE-CANDIDATE-SUMMARY.csv",page_rows)
    cats=Counter(x["match_category"] for x in candidates)
    prios=Counter(x["priority"] for x in candidates)
    arith=Counter(x["arithmetic_check"] for x in candidates)
    amounts=[abs(dec(x["printed_amount"]) or Decimal("0")) for x in candidates]
    summary=dict(
        schema="V16_ROW_CANDIDATE_TRIAGE_01",
        source_PDFs=1349,total_pages=14265,row_screened_pages=total_screen,
        pages_with_potential_numeric_gap=len(page_groups),
        candidate_numeric_rows=len(candidates),
        auto_triaged_duplicate_or_alternate_column=sum(x["auto_triaged"] for x in candidates),
        unresolved_for_targeted_source_review=len(unresolved),
        match_categories=dict(cats),priority_categories=dict(prios),
        arithmetic_screen=dict(arith),
        candidate_amount_thresholds=dict(
            amount_abs_ge_10000=sum(1 for x in amounts if x>=Decimal("10000")),
            amount_abs_ge_1000=sum(1 for x in amounts if x>=Decimal("1000")),
            amount_abs_ge_100=sum(1 for x in amounts if x>=Decimal("100"))),
        highest_candidate_amount=str(max(amounts)) if amounts else "",
        source_visual_verified_rows=0,source_price_truth_verified_rows=0,
        source_price_recall_known=False,official_price_publications=0,
        outputs={
          "all_candidates":str(allpath),
          "unresolved_review_queue":str(DEST/"V16-UNRESOLVED-PRICE-ROW-REVIEW-QUEUE.csv"),
          "top_100":str(DEST/"V16-TOP-100-UNRESOLVED-PRICE-ROW-CANDIDATES.csv"),
          "alternate_columns":str(DEST/"V16-ALTERNATE-PRICE-OR-ADJUSTMENT-COLUMNS.csv"),
          "duplicate_primary":str(DEST/"V16-DUPLICATE-PRIMARY-ROW-HYPOTHESES.csv"),
          "page_summary":str(DEST/"V16-473-PAGE-CANDIDATE-SUMMARY.csv")},
        interpretation="Machine triage only. Alternate/adjustment columns and duplicate hypotheses are not confirmed missing lines. Every remaining candidate still needs source-image row/column semantics confirmation. No prices approved.")
    (DEST/"V16-ROW-CANDIDATE-TRIAGE-SUMMARY.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    report=[
      "# V16 · 2,104条潜在量价组合自动分流报告","",
      f"- 行级机器筛查：{total_screen:,}/14,265页",
      f"- 有潜在数字缺口的页面：{len(page_groups):,}页",
      f"- 机器候选量价组合：{len(candidates):,}条",
      f"- 机器识别为主字段重复或其他价格/调整列：{sum(x['auto_triaged'] for x in candidates):,}条",
      f"- 仍需针对性原图确认：{len(unresolved):,}条",
      "",
      "## 分类",""]
    for name,n in cats.most_common():report.append(f"- {name}：{n:,}条")
    report += ["","## 解释","",
      "“自动分流”不是删除数据，也不是判定价格正确。主字段重复假设与其他价格/调整列先从“漏提项目行”队列分开；它们仍保存在独立CSV，供后续判断是否属于送审价、审定价、供应商报价或调整金额。",
      "剩余队列按金额、来源风险、项目名称/数量匹配线索排序。金额乘算通过只是机器算术筛查，不证明源PDF印刷值、单位、合同版本、列归属或漏提召回率正确。",
      "独立V6文字复读已经完成；本报告纠正旧候选证据中“第二OCR尚未完成”的陈旧标记，但没有更改原始证据文件。",
      "正式价格数据库和V9人工审核队列未被修改；本报告没有批准或发布任何价格。"]
    (DEST/"V16-ROW-CANDIDATE-TRIAGE-REPORT.md").write_text("\n".join(report)+"\n",encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

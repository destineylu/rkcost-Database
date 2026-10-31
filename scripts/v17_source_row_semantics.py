"""V17 isolated source-geometry context binding for V16 price-row hypotheses.

Reads frozen original OCR, independent numeric GPU QA, V16 triage CSV.
Produces machine-proposed project name, units, header/price-stage hints,
same-row alternative-column clusters and source bounding boxes. This is
NOT source-truth verification, never modifies original OCR or any review/
Registry/price database. Confidence labels are internal evidence strength.
"""
from __future__ import annotations
import csv,json,re,unicodedata,sqlite3
from difflib import SequenceMatcher
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
LEDGER=BASE/"v16-full-source-acceptance/v16-all-1349-source-ledger.sqlite3"
DIR=BASE/"v16-full-source-acceptance/v16-row-candidate-triage"
INPUT=DIR/"V16-UNRESOLVED-PRICE-ROW-REVIEW-QUEUE.csv"
GPU=DIR/"V16-2104-NUMERIC-CROP-INDEPENDENT-OCR.csv"
VARIANTS=DIR/"V16-NUMERIC-CROP-VARIANT-RECHECK.csv"
OUTPUT=DIR/"V17-UNRESOLVED-ROW-GEOMETRY-AND-SEMANTICS.csv"
PRIORITY=DIR/"V17-TOP-100-SEMANTICALLY-ANCHORED-CANDIDATES.csv"
CLUSTERS=DIR/"V17-POSSIBLE-ALTERNATE-PRICE-COLUMN-ROW-CLUSTERS.csv"
SUMMARY=DIR/"V17-ROW-CONTEXT-BINDING-SUMMARY.json"

UNITS={"m","m2","m3","mm","cm","km","kg","g","t","吨","千克","米","平方米","立方米",
       "个","只","件","套","台","组","项","樘","块","根","张","把","支","扇","处","座",
       "点","条","延米","平米","立方","工日","工时","小时","日","天","月","年","次",
       "户","口","间","幅","台班","系统","批","宗","式","部","㎡","m²","m³",
       "100m","100m2","100m3","m/套","㎡/套","m2/套","m3/套","元","sum",
       "lump sum","ea","pcs","pc","set","sets","lot","lots","unit"}
SKIP_NAME_PREFIX=("材质","规格","型号","技术","安装方式","连接形式","连接方式","安装高度",
                  "图纸","项目特征","数量","工作内容","施工方法","设计要求","品牌",
                  "压力试验","包括但不限于","详见","甲方","乙方","清单","单位","合计",
                  "金额","综合单价","合价","单价")
HEADER_TERMS=("送审","审定","审减","报价","投标","结算","综合单价","含税单价",
              "不含税单价","参考价","单价","合价","金额","限价","控制价",
              "unit price","amount","rate","total","bid","tender")

def nf(s):
    return unicodedata.normalize("NFKC",str(s or "")).strip()
def strip_code(s):
    s=nf(s)
    s=re.sub(r"^\s*[0-9]{8,15}\s*","",s)
    s=re.sub(r"^\s*[0-9]{2,6}[A-Za-z]{0,3}[0-9]{2,7}\s*","",s)
    s=re.sub(r"^\s*[\d]{1,3}[.)、\s]+\s*","",s)
    s=re.sub(r"^\s*(?:项目名称|名称)\s*[:：]\s*","",s)
    return s.strip(" ,;:：|")
def normalized_unit(s):
    s=nf(s).lower().replace("²","2").replace("³","3").replace(" ","")
    s=s.replace("㎥","m3").replace("㎡","m2")
    return s
def is_unit(s):
    n=normalized_unit(s)
    return n in {normalized_unit(x) for x in UNITS}
def meaningful_name(s):
    s=strip_code(s)
    c=sum("\u4e00"<=ch<="\u9fff" for ch in s)
    if c<2 or len(s)>105:return ""
    if any(s.startswith(x) for x in SKIP_NAME_PREFIX):return ""
    if re.match(r"^\s*(?:[0-9]+[.)、]|[0-9]+[:：])",s):return ""
    # Avoid specification lines containing dimensions and many punctuation
    # marks where there is no clear item-description region.
    if sum(ch in ":：；;=" for ch in s)>=2:return ""
    return s
def ocr_tokens(path):
    if not path or not Path(path).is_file():return []
    try:doc=json.loads(Path(path).read_text("utf8"))
    except Exception:return []
    texts=doc.get("rec_texts") or doc.get("texts") or []
    boxes=doc.get("rec_boxes") or doc.get("boxes") or []
    scores=doc.get("rec_scores") or doc.get("scores") or []
    out=[]
    for i,(s,b) in enumerate(zip(texts,boxes)):
        if not isinstance(b,(list,tuple)) or len(b)!=4:continue
        try:x0,y0,x1,y1=map(float,b)
        except Exception:continue
        if x1<=x0 or y1<=y0:continue
        t=str(s).strip()
        if not t:continue
        score=float(scores[i]) if i<len(scores) and scores[i] is not None else 0
        out.append(dict(text=t,x=(x0+x1)/2,y=(y0+y1)/2,box=[x0,y0,x1,y1],
                        confidence=score,index=i))
    return out
def name_hint_consistency(proposal,hint):
    a="".join(c for c in nf(strip_code(proposal)).lower() if c.isalnum())
    b="".join(c for c in nf(strip_code(hint)).lower() if c.isalnum())
    if not a:return "NO_GEOMETRIC_NAME",0.0
    if not b or "名称待原图确认" in b or len(b)<3:
        return "HINT_MISSING_OR_TOO_SHORT",0.0
    ratio=SequenceMatcher(None,a,b).ratio()
    if min(len(a),len(b))>=4 and (a in b or b in a):
        return "NAME_HINT_INDEPENDENTLY_CONSISTENT",1.0
    if min(len(a),len(b))>=3 and ratio>=.67:
        return "NAME_HINT_INDEPENDENTLY_CONSISTENT",round(ratio,4)
    return "GEOMETRIC_NAME_AND_NEARBY_HINT_DIFFER",round(ratio,4)

def get_row_y(row):
    try:return float(row["row_y"])
    except (TypeError,ValueError,KeyError):pass
    # Seven reused V14 hypotheses omit row_y; derive it from the anchored
    # printed amount bounding box rather than guessing a page location.
    try:
        box=json.loads(row.get("numeric_box_json") or row.get("numeric_bbox_json") or "{}")["amount"]
        return (float(box[1])+float(box[3]))/2
    except Exception:return None

def context_bind(row,tokens):
    y=get_row_y(row)
    try:boxes=json.loads(row.get("numeric_box_json") or "{}")
    except Exception:boxes={}
    if y is None or not all(k in boxes for k in ("quantity","unit_price","amount")):
        return dict(status="NUMERIC_BOX_MISSING",name="",unit="",name_evidence=[],
                    unit_evidence=[],scope_tokens=[],bbox=None,header_count=0)
    qty=boxes["quantity"];xq=(float(qty[0])+float(qty[2]))/2
    # Explicit unit before the quantity column; ensure it belongs to the
    # candidate baseline rather than prior/next item (<=22 px vertically).
    units=[t for t in tokens if is_unit(t["text"]) and 18<xq-t["x"]<220
           and abs(t["y"]-y)<=22 and t["confidence"]>=.42]
    units.sort(key=lambda t:(abs(t["y"]-y)*2+abs(xq-t["x"]-77)*.08,
                             -t["confidence"]))
    unit=units[0] if units else None
    if unit:
        # On source BOQ pages with independent project-features columns,
        # descriptive OCR near x=(unit-110) is specification text, not the
        # project-name cell. Use the more conservative item-name band.
        name_right=unit["x"]-145
    else:
        name_right=xq-225
    nearby=[t for t in tokens if t["x"]<name_right and t["x"]>30
            and abs(t["y"]-y)<=30 and t["confidence"]>=.50]
    candidates=[]
    for t in nearby:
        name=meaningful_name(t["text"])
        if name:
            # Favor line baseline alignment and the left item-name column.
            score=(2*len(name)+min(12,len(name))
                   -abs(t["y"]-y)*.8-t["x"]*.0005)
            candidates.append((score,t,name))
    candidates.sort(key=lambda x:x[0],reverse=True)
    chosen=candidates[0][1] if candidates else None
    selected=[]
    if chosen:
        selected=[chosen]
        # Join short OCR fragments of the same split line, especially
        # "不锈钢井盖采 / 购". Exclude a separate preceding row.
        for t in sorted(nearby,key=lambda x:(x["y"],x["x"])):
            if t["index"]==chosen["index"]:continue
            if abs(t["y"]-chosen["y"])>20:continue
            s=strip_code(t["text"])
            if not s or len(s)>8 or re.fullmatch(r"[0-9.-]+",s):continue
            if re.search(r"[A-Za-z]{3,}",s) and not re.search(r"[\u4e00-\u9fff]",s):continue
            if t["x"]<chosen["x"]-55 or t["x"]>chosen["x"]+85:continue
            if sum("\u4e00"<=c<="\u9fff" for c in s)<1:continue
            if any(s.startswith(x) for x in SKIP_NAME_PREFIX):continue
            selected.append(t)
    # Preserve natural reading order. When name spans two vertical lines,
    # the short tail fragment appears on the next line.
    selected.sort(key=lambda t:(t["y"],t["x"]))
    name="".join(strip_code(t["text"]) for t in selected)
    if chosen and not name:name=strip_code(chosen["text"])
    # Do not overjoin a two-name row or invent text.
    if len(name)>100:
        name=strip_code(chosen["text"]) if chosen else ""
        selected=[chosen] if chosen else []
    header=[t for t in tokens if t["y"]<y-25 and
            t["y"]>=max(0,y-900) and any(z in nf(t["text"]).lower() for z in
            HEADER_TERMS) and t["confidence"]>=.45]
    header.sort(key=lambda z:(z["y"],z["x"]))
    # Near-header evidence only; vendor/bid/scope still requires true column
    # provenance, not merely arbitrary text in a table title.
    header=header[-25:]
    if unit and name and selected:
        status="NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED"
    elif unit:
        status="UNIT_LINKED_NAME_INCOMPLETE"
    elif name:
        status="NAME_LINKED_UNIT_INCOMPLETE"
    else:status="NAME_AND_UNIT_NOT_LINKED"
    used=[b for b in boxes.values()]
    used +=[t["box"] for t in selected]
    if unit:used.append(unit["box"])
    rect=[round(min(b[0] for b in used),1),round(min(b[1] for b in used),1),
          round(max(b[2] for b in used),1),round(max(b[3] for b in used),1)]
    return dict(status=status,name=name,unit=unit["text"] if unit else "",
        name_evidence=[dict(text=t["text"],bbox=t["box"],score=t["confidence"]) for t in selected],
        unit_evidence=([dict(text=unit["text"],bbox=unit["box"],score=unit["confidence"])] if unit else []),
        scope_tokens=[dict(text=t["text"],x=round(t["x"],1),y=round(t["y"],1)) for t in header],
        bbox=rect,header_count=len(header))
def load_rows(path):
    if not path.exists():return {}
    with path.open("r",encoding="utf-8-sig",newline="") as f:return {r["candidate_id"]:r for r in csv.DictReader(f)}
def page_clusters(rows):
    groups=defaultdict(list)
    for row in rows:groups[(row["source_sha256"],row["page"])].append(row)
    clusters=[]
    for (_,page),items in groups.items():
        items.sort(key=lambda r:get_row_y(r) if get_row_y(r) is not None else -100000)
        groups2=[]
        for r in items:
            y=get_row_y(r)
            if y is None:
                groups2.append(dict(mean_y=-100000-len(groups2)*20,items=[r]))
                continue
            # Row y within 9 pixels can represent multiple vendors'/price
            # stages' rates in adjacent columns. Include item-name agreement
            # as a conservative guard against cross-row fusion.
            compatible=[g for g in groups2 if abs(y-g["mean_y"])<=9 and
                        (r["quantity"]==g["items"][0]["quantity"])]
            if compatible:
                g=min(compatible,key=lambda z:abs(y-z["mean_y"]))
                g["items"].append(r);g["mean_y"]=sum(float(x["row_y"]) for x in g["items"])/len(g["items"])
            else:groups2.append(dict(mean_y=y,items=[r]))
        for index,g in enumerate(groups2,1):
            members=g["items"]
            cluster_id=members[0]["source_sha256"][:16]+":"+page+":"+str(index)
            for r in members:
                r["same_source_row_cluster_id"]=cluster_id
                r["same_row_price_column_candidate_count"]=len(members)
                r["possible_multiple_price_columns"]=len(members)>1
            if len(members)>1:
                clusters.append(dict(source_id=members[0]["source_id"],page=page,
                    cluster_id=cluster_id,candidates=len(members),
                    item_hints=" | ".join(x["context_name_proposal"] for x in members),
                    quantity=members[0]["quantity"],
                    candidate_amounts=" | ".join(x["printed_amount"] for x in members),
                    candidate_unit_prices=" | ".join(x["unit_price"] for x in members),
                    source_pdf_path=members[0]["source_pdf_path"],
                    source_row_truth_verified=False))
    return clusters

def main():
    with INPUT.open("r",encoding="utf-8-sig",newline="") as f:inputs=list(csv.DictReader(f))
    gpu=load_rows(GPU);variants=load_rows(VARIANTS)
    with closing(sqlite3.connect("file:"+LEDGER.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        pagepaths={(sha,int(p)):str(ocr or "") for sha,p,ocr in
                   db.execute("SELECT source_sha,page,original_ocr_json FROM pages")}
    page_cache={}
    results=[]
    for row in inputs:
        key=(row["source_sha256"],int(row["page"]))
        if key not in page_cache:page_cache[key]=ocr_tokens(pagepaths.get(key,""))
        ctx=context_bind(row,page_cache[key])
        hint_state,hint_sim=name_hint_consistency(ctx["name"],row["item_hint"])
        gr=gpu.get(row["candidate_id"],{})
        vr=variants.get(row["candidate_id"],{})
        three=gr.get("all_three_fields_agree")=="True"
        arith=gr.get("gpu_arithmetic_check")=="GPU_CROP_TRIPLE_ARITHMETIC_PASS"
        if three and arith:digit_status="DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT"
        elif vr.get("variant_recheck_status")=="VARIANT_CONSENSUS_SUPPORTS_ORIGINAL_CANDIDATE" and vr.get("variant_arithmetic_check")=="VARIANT_CONSENSUS_ARITHMETIC_PASS":
            digit_status="THREE_VARIANTS_SUPPORT_ORIGINAL_BUT_BASELINE_DISAGREES"
        elif gr.get("gpu_fields_done")=="3":
            digit_status="NUMERIC_OCR_UNRESOLVED_OR_CONFLICT"
        else:digit_status="NUMERIC_OCR_INCOMPLETE"
        output=dict(
            candidate_id=row["candidate_id"],source_id=row["source_id"],
            source_sha256=row["source_sha256"],page=row["page"],
            item_name_proposal=ctx["name"],unit_proposal=ctx["unit"],
            context_name_proposal=ctx["name"] or row["item_hint"],
            original_ocr_item_hint=row["item_hint"],
            context_bind_status=ctx["status"],
            name_hint_cross_evidence=hint_state,
            name_hint_similarity=hint_sim,
            independent_gpu_numeric_status=digit_status,
            quantity=row["quantity"],unit_price=row["unit_price"],
            printed_amount=row["printed_amount"],machine_drafts=row["machine_drafts"],
            original_candidate_category=row["match_category"],priority=row["priority"],
            original_ocr_json=pagepaths.get(key,""),
            name_bbox_score_json=json.dumps(ctx["name_evidence"],ensure_ascii=False),
            unit_bbox_score_json=json.dumps(ctx["unit_evidence"],ensure_ascii=False),
            source_row_bbox_json=json.dumps(ctx["bbox"]),
            price_header_context_json=json.dumps(ctx["scope_tokens"],ensure_ascii=False),
            price_stage="UNKNOWN_NEEDS_COLUMN_SCOPE_BINDING",
            source_pdf_path=row["source_pdf_path"],
            source_raster_path=row["source_raster_path"],
            independent_raster_sha=row["independent_raster_sha"],
            original_candidate_evidence=row["candidate_evidence_gzip"],
            numeric_bbox_json=row["numeric_box_json"],
            row_y=row["row_y"],
            source_visual_verified=False,source_full_price_row_census_verified=False,
            source_contract_price_stage_verified=False,
            safe_for_machine_review_queue=True,
            safe_for_formal_price_publication=False)
        results.append(output)
    clusters=page_clusters(results)
    def write(path,records):
        if not records:return
        with path.open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(records[0].keys()))
            w.writeheader();w.writerows(records)
    # Prioritize numeric disagreements and context/hint cross-evidence.
    # Even consistent machine evidence is NOT formal price/source approval.
    results.sort(key=lambda r:(
        0 if r["independent_gpu_numeric_status"]=="NUMERIC_OCR_UNRESOLVED_OR_CONFLICT" else 1,
        0 if r["context_bind_status"]=="NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED" and
             r["name_hint_cross_evidence"]=="NAME_HINT_INDEPENDENTLY_CONSISTENT" else 1,
        0 if r["priority"].startswith("P0") else 1,
        -float(r["printed_amount"].replace(",",""))))
    write(OUTPUT,results)
    write(PRIORITY,results[:100])
    write(CLUSTERS,clusters)
    context=Counter(x["context_bind_status"] for x in results)
    numerics=Counter(x["independent_gpu_numeric_status"] for x in results)
    hint_check=Counter(x["name_hint_cross_evidence"] for x in results)
    both_supported=sum(x["context_bind_status"]=="NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED" and
      x["name_hint_cross_evidence"]=="NAME_HINT_INDEPENDENTLY_CONSISTENT" for x in results)
    summary=dict(
        schema="V17_SOURCE_ROW_GEOMETRY_CONTEXT_PROPOSALS_01",
        total_unresolved_rows=len(results),
        pages_with_unresolved_candidate_rows=len(set((x["source_id"],x["page"]) for x in results)),
        numeric_double_OCR_agreed=numerics.get("DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT",0),
        source_name_and_unit_proposed=context.get("NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED",0),
        name_and_unit_with_two_OCR_name_clues_consistent=both_supported,
        name_and_unit_proposals_without_cross_evidence_consistency=
          context.get("NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED",0)-both_supported,
        name_or_unit_incomplete=len(results)-context.get("NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED",0),
        context_status_counts=dict(context),name_hint_status_counts=dict(hint_check),
        numeric_status_counts=dict(numerics),
        same_row_multiple_price_column_clusters=len(clusters),
        rows_in_multiple_price_column_clusters=sum(int(x["same_row_price_column_candidate_count"])>1 for x in results),
        still_requires_full_source_price_row_census=True,
        confirmed_source_price_row_truth=0,approved_price_rows=0,
        interpretation="Geometric name/unit binding and vendor/stage clusters are machine hypotheses; no price authorized.",
        outputs=dict(full_csv=str(OUTPUT),top100_csv=str(PRIORITY),
                     multiple_column_clusters_csv=str(CLUSTERS)))
    SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

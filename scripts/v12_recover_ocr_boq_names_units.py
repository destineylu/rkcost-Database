"""V12 OCR source-cell-bound recovery of BOQ item names and units.

Separate item_code and title even when OCR merged both in one rectangle;
find continuation in item-name column, exclude adjacent feature-description
column. No guessed units, contract meaning or official price.
Read original saved OCR, verify frozen source/JPEG SHA against V11 evidence.
"""
from __future__ import annotations
import csv,json,re,sqlite3,hashlib
from collections import defaultdict,Counter
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
DB=BASE/"machine-drafts.sqlite3"
SOURCE=QA/"V11-900-ORIGINAL-IMAGE-BOQ-ROW-EVIDENCE.csv"
# Only literal glyph replacements of common OCR mis-renderings are permitted.
# Ambiguous OCR units (e.g. Roman numeral II standing for m?) remain held.
EXACT_UNITS={"m","m2","m3","㎡","m²","m³","mm","cm","km","kg","t",
  "个","台","套","项","根","节","组","处","樘","米","平方米","立方米",
  "片","块","次","张","箱","只","盏","支","樽","kg","L","kW","座","吨"}
SAFE_UNIT_ALIASES={"m²":"m2","m³":"m3","㎡":"m2","立方米":"m3","平方米":"m2"}
CODE=re.compile(r"(?<!\d)\d{9,12}(?!\d)")
ORD_PREFIX=re.compile(r"^\s*(?:[|\u2502]+)?(?:0?[一二三四五六七八九十]+[、.]|\d{1,3}[、.:：])\s*")
INVALID_NAME=re.compile(r"^[\d\s.,|+\-]+$")
FEATURE_START=re.compile(r"^\s*(?:\d{1,2}[.、]|规格|安装|工程内容|名称[:：]|规格[:：]|材质[:：]|备注[:：]|特征[:：]|型号[:：])")
def normalize_name(x):
    x=re.sub(r"\s+"," ",str(x)).strip(" |-│")
    return x
def join(lines):
    return normalize_name("".join(normalize_name(x) for x in lines))
def write_csv(path,rows):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        writer.writeheader();writer.writerows(rows)
    tmp.replace(path)
def best_name(r,tokens):
    itemcode=r["printed_item_code"]
    boxes=json.loads(r["printed_cells_ocr_box_json"])
    cbox=boxes["printed_code"]
    cx=(cbox[0]+cbox[2])/2;cy=(cbox[1]+cbox[3])/2
    y=float(r["printed_row_baseline_y"])
    qx=boxes["quantity"][0]
    # Entire item name column ends before project feature description.
    # The feature separator is reconstructed from original code box x width.
    # BOQ left columns: the feature-description column starts around x380
    # in the frozen 2x machine JPEG layout. Exclude it entirely.
    name_end=min(qx-160,max(340.0,cbox[0]+214),379.0)
    line=[]
    def in_name(t):
        x0,y0,x1,y1=t["box"]
        mid=(y0+y1)/2
        return (x0<name_end and x1>cbox[0]-3
                and abs(mid-cy)<33 and abs(mid-y)<33)
    for t in tokens:
        if not in_name(t):continue
        z=normalize_name(t["text"])
        if not z:continue
        # A code with suffix supplies name evidence, never auto-suffix numbers.
        m=CODE.search(z)
        if m and m.group(0)==itemcode:
            suffix=normalize_name(z[m.end():]).strip("|┃")
            if suffix and not INVALID_NAME.fullmatch(suffix):
                line.append(dict(y=t["center_y"],x=t["box"][0],txt=suffix,
                                 score=t["score"],source="CODE_SUFFIX"))
            continue
        if re.fullmatch(r"\d{1,12}",z) or re.fullmatch(r"\d{1,3}[.、]?",z):continue
        if FEATURE_START.search(z) and t["box"][0]>cbox[2]+90:continue
        if t["box"][0]>name_end-10:continue
        if t["box"][0]>cbox[2]+100 and abs(t["center_y"]-cy)>22:continue
        # Prevent including table header labels, totals or adjacent row names.
        if abs(t["center_y"]-cy)>30:continue
        if t["box"][0]<cbox[2]-8 and z.startswith(itemcode):continue
        line.append(dict(y=t["center_y"],x=t["box"][0],txt=z,score=t["score"],
                         source="NAME_COLUMN"))
    # Mixed code+name often has a suffix in the code box and one continuation
    # directly below; separate plain-code cases should use nearby name column.
    parts=sorted(line,key=lambda x:(x["y"],x["x"]))
    # Unique OCR token identity, preserve order.
    seen=set();dedup=[]
    for p in parts:
        k=(p["txt"],round(p["y"],1),round(p["x"],1))
        if k in seen:continue
        seen.add(k);dedup.append(p)
    # Drop neighboring project's name: we only trust tokens near this row.
    # Multiple lines in a name field cannot be arbitrarily long.
    dedup=dedup[:4]
    name=join([x["txt"] for x in dedup])
    # A lone OCR part can appear both as the suffix of code+name and
    # as a separate token. Such exact doubling is extraction artifact.
    if len(name)>=4 and len(name)%2==0 and name[:len(name)//2]==name[len(name)//2:]:
        name=name[:len(name)//2]
    if not name or INVALID_NAME.fullmatch(name) or len(name)<2:
        return "", "NO_SOURCED_NAME",[],0
    if len(name)>140:return "", "LONG_OR_MIXED_NAME_AMBIGUOUS",dedup,0
    if any("CODE_SUFFIX"==p["source"] for p in dedup):
        label="SOURCE_CODE_SUFFIX"
    else:
        label="SOURCE_NEAR_CODE_NAME_COLUMN"
    if len(dedup)>1:label+="_WITH_CONTINUATION"
    confidence=min(x["score"] for x in dedup)
    return name,label,dedup,round(confidence,4)
def unit_from_ocr(r,tokens):
    old=normalize_name(r["unit_ocr"])
    if old in EXACT_UNITS:
        return SAFE_UNIT_ALIASES.get(old,old),"OCR_EXACT_UNIT_MATCH",old
    if old in SAFE_UNIT_ALIASES:
        return SAFE_UNIT_ALIASES[old],"OCR_EQUIVALENT_UNIT_GLYPH",old
    # Never infer m² from malformed Unicode or a counterpart source file.
    return "","OCR_UNIT_AMBIGUOUS_NEEDS_IMAGE",old
def run():
    with SOURCE.open("r",encoding="utf-8-sig",newline="") as f:original=list(csv.DictReader(f))
    if len(original)!=900:raise ValueError("V11 source row set changed")
    keys={(r["source_sha256"],int(r["source_pdf_page"])) for r in original}
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        data={(a,b):(c,d) for a,b,c,d in db.execute("select source_sha256,page_number,ocr_json,image_sha256 from machine_page_checkpoint where draft_count=0")
              if (a,b) in keys}
    if len(data)!=len(keys):raise ValueError("Source checkpoint keys missing")
    cache={};out=[];stats=Counter()
    for r in original:
        k=(r["source_sha256"],int(r["source_pdf_page"]))
        if k not in cache:
            path,sha=data[k]
            if sha!=r["machine_image_expected_sha256"]:raise ValueError("Page machine render sha changed")
            d=json.loads(Path(path).read_text("utf8"))
            tokens=[]
            for i,(text,rect) in enumerate(zip(d["rec_texts"],d["rec_boxes"])):
                if not text or len(rect)<4:continue
                x0,y0,x1,y1=map(float,rect[:4])
                tokens.append(dict(text=str(text),box=[x0,y0,x1,y1],
                     center_x=(x0+x1)/2,center_y=(y0+y1)/2,
                     score=round(float(d["rec_scores"][i]),4) if i<len(d["rec_scores"]) else 0))
            cache[k]=tokens
        name,namemode,sourcecells,nameconfidence=best_name(r,cache[k])
        unit,unitmode,printedunit=unit_from_ocr(r,cache[k])
        if name:stats["has_sourced_name"]+=1
        if unit:stats["has_literal_unit"]+=1
        stats["name:"+namemode]+=1
        stats["unit:"+unitmode]+=1
        clear=(bool(name) and bool(unit) and r["full_length_item_code"]=="TRUE" and
               r["numeric_ocr_source_and_rendering_strong"]=="TRUE" and nameconfidence>=.83)
        if clear:
            # Fail closed for project-feature spillover and source-name
            # tokens far from the printed code cell baseline.
            clear=all(abs(v["y"]-float(r["printed_row_baseline_y"]))<=30
                      and v["x"]<379 for v in sourcecells)
            clear &= not bool(re.search(r"\d+[.、](?:安装|名称|规格|材质|型号|连接|配管|工程)",name))
            clear &= len(name)<=90
        if clear:stats["ready_for_staging_as_unconfirmed_proposal"]+=1
        out.append(dict(**r,source_bound_item_name=name,
                   source_name_capture_method=namemode,
                   source_name_ocr_confidence=nameconfidence,
                   source_name_cells_json=json.dumps(sourcecells,ensure_ascii=False),
                   source_bound_unit=unit,
                   source_unit_capture_method=unitmode,
                   original_unreliable_unit_ocr_text=printedunit,
                   independent_document_text_check_completed=False,
                   output_is_proposed_OCR_not_human=True,
                   staging_ready_MACHINE_ONLY=str(clear).upper(),
                   original_image_human_inspected=False))
    write_csv(QA/"V12-900-NAME-UNIT-RECONCILIATION.csv",out)
    result=dict(utc=datetime.now(timezone.utc).isoformat(),input_machine_candidate_rows=900,
       checked_pages=len(cache),recognized_names=stats["has_sourced_name"],
       literal_source_units=stats["has_literal_unit"],
       staging_ready_machine_only=stats["ready_for_staging_as_unconfirmed_proposal"],
       status_labels=dict(stats),
       all_other_rows_held_for_more_evidence=900-stats["ready_for_staging_as_unconfirmed_proposal"],
       no_machine_or_V9_writes=True,not_actual_RK_human_approval=True)
    (QA/"V12-NAME-UNIT-SOURCE-BINDING-SUMMARY.json").write_text(
        json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

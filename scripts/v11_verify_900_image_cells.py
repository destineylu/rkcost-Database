"""V11 second-stage evidence for 900 zero-draft BOQ OCR proposals.

Original SHA PDF + existing original rendering JPEG SHA + per-field pixel ink
+ printed column OCR boxes and decimal math. No price approvals or SQLite
writes. High-confidence screening is NOT correct-price or completeness proof.
"""
from __future__ import annotations
import csv,json,re,hashlib
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
from contextlib import closing
import sqlite3
from PIL import Image,ImageStat
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
SRC=QA/"V11-ZERO-DRAFT-BOQ-STRICT-ROW-PROPOSALS.csv"
ORIG=BASE/"machine-drafts.sqlite3"
VALID_UNITS={"m","m2","m3","㎡","m²","m³","mm","cm","km","kg","t","个","台","套","项","根","节","组","处","樘","米","平方","平方米","立方米","片","块","次","张","箱","只","盏","m³","m²"}
def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for p in iter(lambda:f.read(1<<20),b""):h.update(p)
    return h.hexdigest()
def writecsv(path,rows):
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore");w.writeheader();w.writerows(rows)
    temp.replace(path)
def run():
    with SRC.open("r",encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    if len(rows)!=900:raise ValueError("V11 900 line-source cohort has changed")
    keys={(r["source_sha256"],int(r["source_pdf_page"])) for r in rows}
    with closing(sqlite3.connect("file:"+ORIG.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        provenance={(r["source_sha256"],int(r["page_number"])):dict(r) for r in db.execute("""
          select c.source_id,c.page_number,c.source_sha256,c.image_path,c.image_sha256,
               c.ocr_json,d.source_path,c.draft_count
          from machine_page_checkpoint c join source_documents d on d.sha=c.source_sha256
          where c.draft_count=0 and c.status!='ERROR'
        """) if (r["source_sha256"],int(r["page_number"])) in keys}
    if set(provenance)!=keys:raise ValueError("Original OCR page source identity inconsistent")
    evidence_by_page=defaultdict(list)
    for row in rows:evidence_by_page[(row["source_sha256"],int(row["source_pdf_page"]))].append(row)
    prepared=[];faults=Counter();sha_verified=set()
    for idx,(pagekey,group) in enumerate(evidence_by_page.items(),1):
        p=provenance[pagekey];image_path=Path(p["image_path"])
        if p["draft_count"]!=0:raise ValueError("Page unexpectedly changed to machine draft")
        if not image_path.is_file() or not p["image_sha256"] or sha(image_path)!=p["image_sha256"]:
            raise ValueError("OCR rendering JPEG SHA mismatch "+str(pagekey))
        if p["source_sha256"] not in sha_verified:
            if sha(p["source_path"])!=p["source_sha256"]:
                raise ValueError("Frozen original PDF SHA mismatch "+str(pagekey))
            sha_verified.add(p["source_sha256"])
        with Image.open(image_path) as input_image:
            img=input_image.convert("L")
            for r in group:
                boxes=json.loads(r["printed_cells_ocr_box_json"])
                if set(boxes)!=set(("quantity","comprehensive_rate","amount","printed_code")):
                    raise ValueError("Cell bbox roles changed")
                columns={}
                valid_ink=True
                for k in ("quantity","comprehensive_rate","amount"):
                    a=boxes[k]
                    if len(a)!=4:raise ValueError("Non-rectangle field box")
                    left,top,right,bottom=[float(x) for x in a]
                    x0=max(0,int(left)-2);y0=max(0,int(top)-2)
                    x1=min(img.width,int(right)+3);y1=min(img.height,int(bottom)+3)
                    if x0>=x1 or y0>=y1:raise ValueError("Invalid OCR box")
                    tile=img.crop((x0,y0,x1,y1))
                    state=ImageStat.Stat(tile)
                    ink=state.stddev[0]>5 and tile.getextrema()[0]<175
                    columns[k]=dict(pixel_variance=round(state.stddev[0],3),
                                    pixel_min=tile.getextrema()[0],ink_detected=ink,
                                    crop_box=[x0,y0,x1,y1])
                    valid_ink &= ink
                rates=[float(r[x]) for x in ("quantity_ocr_confidence","rate_ocr_confidence","amount_ocr_confidence")]
                confidence=min(rates)
                valid_unit=r["unit_ocr"] in VALID_UNITS
                strict_item_code=len(r["printed_item_code"])>=10
                has_name=len(r["item_name_ocr_fragment"].strip())>=2
                strong=valid_unit and strict_item_code and confidence>=.9 and valid_ink
                if not valid_ink:risk="MISSING_IMAGE_INK"
                elif confidence<.9:risk="OCR_NUMERIC_CONFIDENCE_LT_90"
                elif not strict_item_code:risk="SHORT_OR_UNTRUSTED_ITEM_CODE"
                elif not valid_unit:risk="UNIT_TEXT_UNRELIABLE"
                elif not has_name:risk="NAME_OMITTED_OR_MULTILINE"
                else:risk="OCR_NUMERIC_AND_GEOMETRY_STRONG"
                faults[risk]+=1
                prepared.append(dict(**r,
                    provenance_pdf_sha256_checked="TRUE",
                    machine_ocr_image_sha256_verified="TRUE",
                    machine_ocr_image_path=str(image_path),
                    machine_image_expected_sha256=p["image_sha256"],
                    all_three_numeric_image_cells_have_ink=str(valid_ink).upper(),
                    minimum_ocr_numeric_recognition_confidence=round(confidence,4),
                    recognized_unit_trusted=str(valid_unit).upper(),
                    full_length_item_code=str(strict_item_code).upper(),
                    full_item_name_still_requires_original_visual_review="TRUE",
                    risk_classification=risk,
                    numeric_ocr_source_and_rendering_strong=str(strong).upper(),
                    numeric_cell_pixel_proof_json=json.dumps(columns),
                    original_page_independent_text_verification=False,
                    case_ready_for_formal_price_publication=False,
                    not_all_printed_detail_rows_found_or_recalled_proven=True))
        if idx%75==0:print("V11_ORIGINAL_IMAGE_CELL_CHECK",idx,"/",len(evidence_by_page),flush=True)
    if len(prepared)!=900:raise ValueError("Missing row after processing")
    writecsv(QA/"V11-900-ORIGINAL-IMAGE-BOQ-ROW-EVIDENCE.csv",prepared)
    report=dict(utc=datetime.now(timezone.utc).isoformat(),OCR_same_row_math_candidates=len(prepared),
      separate_source_PDFs_sha256_verified=len(sha_verified),
      zero_machine_row_source_pages_image_SHA_checked=len(evidence_by_page),
      evidence_risk_groups=dict(faults),
      strict_code_recognized_unit_good_numeric_confidence_and_image_ink=sum(x["numeric_ocr_source_and_rendering_strong"]=="TRUE" for x in prepared),
      candidate_fields_always_require_visual_business_context=True,
      source_pdf_exact_price_recall_unknown=True,
      production_price_count_modified=0,OCR_machine_database_modified=False,V9_review_queue_modified=False)
    (QA/"V11-900-ORIGINAL-IMAGE-BOQ-QUALITY-SUMMARY.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

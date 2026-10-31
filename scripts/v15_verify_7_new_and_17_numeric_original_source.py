"""V15 source-image evidence, seven novel row hypotheses and 17 V5/V6 conflicts.

The seven row names/units reflect assistant inspection of the ORIGINAL rendered
PDF source row image, with saved immutable image SHA checks. Numeric print
parts obscured by seals remain unapproved and machine-only.

17 classifications are research readbacks by assistant from grouped source JPEG
image cuts, NOT RK or qualified surveyor approval. Printed line/cost version
remains uncertain; nothing in V9 or official Registry is modified.
"""
from __future__ import annotations
import csv,hashlib,json,re,sqlite3
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
FOLDER=QA/"v15-source-original-evidence"
FOLDER.mkdir(exist_ok=True)
NEW=QA/"v14-independent-page-layout-1501/v14-independent-v6-detected-new-priced-row-hypotheses.csv"
CONFLICT=QA/"v14-zero-draft-1501-geometry/v14-17-dual-OCR-numeric-disagreements.csv"
MACHINE=BASE/"machine-drafts.sqlite3"
SEVEN={
 ("F1232",42):("920603006001","螺纹法兰阀门安装","个","12_DIGIT_PRINTED","STAMP_OVER_AMOUNT"),
 ("F1232",50):("930702004005","螺纹阀门安装","个","12_DIGIT_PRINTED","STAMP_OVER_AMOUNT"),
 ("F1423",18):("930701003002","钢管安装","m","12_DIGIT_PRINTED","STAMP_OVER_AMOUNT"),
 ("F1808",21):("01B009","石材采购","m2","ALPHANUMERIC_PRINTED_CODE","STAMP_OVER_AMOUNT"),
 ("F1808",28):("0502010010 / 13","石材路面铺装","m2","SPLIT_CODE_NUMBER_ON_MULTIPLE_LINES","STAMP_OVER_AMOUNT"),
 ("F2056",31):("0410010010 / 14","拆除石材路面","m2","SPLIT_CODE_NUMBER_ON_MULTIPLE_LINES","STAMP_OVER_AMOUNT"),
 ("F2764",9):("911309001002","隔墙拆除","m2","12_DIGIT_PRINTED","STAMP_OVER_AMOUNT"),
}
# For all 17 original-source crops inspected by assistant; decisions are
# independent *visual research notes*, never approval or source truth.
# At F1423 p20, the final printed decimal "1" was visible on the original
# image despite v5 text losing it.
EXCEPTIONS={
 ("F1423",20):"V6_VALUE_SUPPORTED_BY_SOURCE_IMAGE_LAST_DIGIT_1",
 ("F1816",29):"SOURCE_IMAGE_SUPPORTS_V5_V6_TRUNCATED_6",
 ("F1816",34):"SOURCE_IMAGE_SUPPORTS_V5_V6_AMOUNT_LOW_CONFIDENCE",
 ("F1816",38):"SOURCE_IMAGE_SUPPORTS_V5_V6_MISREAD_10_48",
 ("F1816",43):"SOURCE_IMAGE_SUPPORTS_V5_V6_DECIMAL_WHITESPACE",
 ("F1816",46):"SOURCE_IMAGE_SUPPORTS_V5_MULTIPLE_ROWS_IN_SAME_PAGE",
 ("F1876",27):"SOURCE_IMAGE_SEAL_OVERPRINT_V6_UNRELIABLE",
 ("F1877",31):"SOURCE_IMAGE_DECIMAL_SEPARATOR_BLURRED",
}
def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(1048576),b""):h.update(b)
    return h.hexdigest()
def readcsv(p):
    with p.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def csvwrite(p,rows):
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        wr=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        wr.writeheader();wr.writerows(rows)
    tmp.replace(p)
def val(x):return Decimal(str(x).replace(",",""))
def main():
    a=readcsv(NEW)
    b=readcsv(CONFLICT)
    if len(a)!=7 or len(b)!=17:raise ValueError("Seven source rows or 17 disagreements changed")
    with sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True) as db:
        page={ (r[0],int(r[1])):r[2:] for r in db.execute("""
           SELECT source_id,page_number,image_path,image_sha256,source_sha256,
                  ocr_json,draft_count FROM machine_page_checkpoint
        """)}
    output=[];summaries=Counter()
    for r in a:
        sid,pg=r["source_id"],int(r["page"])
        shown_code,name,unit,format,seal=SEVEN[(sid,pg)]
        img,img_sha,source_sha,ocr_path,old_drafts=page[(sid,pg)]
        if old_drafts!=0 or source_sha!=r["source_sha256"]:raise ValueError("Changed source page")
        if sha(img)!=img_sha:raise ValueError("Saved original image changed")
        q,p,amount=[val(r[k]) for k in ("proposed_quantity","proposed_unit_price","proposed_amount")]
        tolerance=max(Decimal(".015"),abs(q)*Decimal(".005")+Decimal(".01"))
        if abs(q*p-amount)>tolerance:raise ValueError("Numeric arithmetic incorrect")
        d=json.loads(Path(ocr_path).read_text("utf8"))
        # Only require a short fragment of the confirmed full printed name
        # appears in the original saved OCR; OCR character glyphs can split.
        name_fragments=[str(t) for t in d.get("rec_texts",[])]
        if not any(name[:2] in text for text in name_fragments):raise ValueError("Source OCR name fragment absent "+sid)
        numerics=json.loads(r["same_row_numeric_boxes"])
        with Image.open(img) as im:
            bottom=min(x[1] for x in numerics.values())
            bounds=[max(0,110),max(0,int(bottom)-53),min(im.width,1120),min(im.height,int(bottom)+118)]
            crop=im.convert("RGB").crop(tuple(bounds))
            outfile=FOLDER/(sid+"-page"+str(pg).zfill(3)+"-source-row.jpg")
            crop.save(outfile,quality=90)
        output.append(dict(
            source_id=sid,source_pdf_page=pg,original_OCR_source_SHA=source_sha,
            original_printed_source_page_image=img,
            original_source_render_SHA256=img_sha,
            source_row_crop_path=str(outfile),crop_SHA256=sha(outfile),
            source_row_image_pixel_box=bounds,
            visual_item_code_as_printed=shown_code,
            item_code_identity_condition=format,
            source_row_name_visual_assistant_readback=name,
            source_row_unit_visual_assistant_readback=unit,
            machine_quantity=r["proposed_quantity"],machine_unit_price=r["proposed_unit_price"],
            machine_amount=r["proposed_amount"],numeric_row_box=r["same_row_numeric_boxes"],
            numeric_formula_within_display_rounding_tolerance=True,
            original_image_business_price_stage_not_confirmed=True,
            print_seal_overlap_risk=seal,
            only_some_cells_verifiable_by_current_machine_OCR=True,
            separate_document_source_row_line_count_not_certified=True,
            RK_or_professional_signoff=False,
            V9_unpublished_machine_only=True,
            ready_to_enter_formal_price=False))
        summaries[format]+=1
    csvwrite(FOLDER/"V15-7-original-source-row-fields-machine-corroborated.csv",output)
    results=[];sourceimages=set()
    for r in b:
        sid,pg=r["source_id"],int(r["source_pdf_page"])
        image_path=Path(r["original_machine_source_jpg"])
        if not image_path.is_file():raise ValueError("Missing source image "+str((sid,pg)))
        if image_path not in sourceimages:
            image_original_sha=page[(sid,pg)][1]
            if sha(image_path)!=image_original_sha:raise ValueError("Original source JPEG hash changed")
            sourceimages.add(image_path)
        original=(r["old_primary_quantity"],r["old_primary_unit_price"],r["old_primary_amount"])
        second=(r["independent_v6_quantity"],r["independent_v6_unit_price"],r["independent_v6_amount"])
        image_label=EXCEPTIONS.get((sid,pg),"SOURCE_IMAGE_READBACK_FAVORS_V5_V6_AGREE_OR_V6_LOW_CONFIDENCE")
        if sid=="F1423" and pg==20:
            accepted_visual_candidate="8115.71"
            if r["independent_v6_amount"]!=accepted_visual_candidate:
                raise ValueError("Expected source-last-digit correction changed")
        else:
            accepted_visual_candidate=""  # No automatic price overwrite.
        boxes={k:json.loads(r[k]) for k in
               ("original_image_qty_box","original_image_unit_price_box","original_image_amount_box")}
        t=min(box[1] for box in boxes.values());bt=max(box[3] for box in boxes.values())
        xl=min(box[0] for box in boxes.values());xr=max(box[2] for box in boxes.values())
        with Image.open(image_path) as im:
            rowbox=[max(0,int(xl)-135),max(0,int(t)-19),
                    min(im.width,int(xr)+105),min(im.height,int(bt)+36)]
            cut=im.convert("RGB").crop(rowbox)
            dest=FOLDER/(r["v14_row_evidence_key"]+"-numeric-source.jpg")
            cut.save(dest,quality=94)
        v5_v6_exact=original==second
        group=("V5_V6_NUMERICS_EQUAL_ONLY_CONFIDENCE_WARNING" if v5_v6_exact else
            ("ORIGINAL_IMAGE_V6_LAST_DIGIT_READING_FAVORED" if accepted_visual_candidate else
             "V5_V6_DIFFER_AND_IMAGE_CONTEXT_NEEDS_SOURCE_ACCEPTANCE"))
        summaries["dispute:"+group]+=1
        results.append(dict(
          source_id=sid,original_PDF_page=pg,key=r["v14_row_evidence_key"],
          original_source_pdf_SHA256=r["original_PDF_sha256"],
          machine_OCR_source_image_path=str(image_path),
          original_source_image_SHA256=page[(sid,pg)][1],
          original_source_number_crop_path=str(dest),crop_SHA256=sha(dest),
          cropped_original_picture_bbox=rowbox,
          source_image_AI_readback_group=image_label,
          OCRv5_quantity=original[0],OCRv5_rate=original[1],OCRv5_amount=original[2],
          OCRv6_quantity=second[0],OCRv6_rate=second[1],OCRv6_amount=second[2],
          reason=group,visually_supportable_amount_candidate=accepted_visual_candidate,
          printed_amount_correction_requires_actual_source_signoff=True,
          formal_price_publishable=False,professionally_HUMAN_CONFIRMED=False))
    csvwrite(FOLDER/"V15-17-source-image-visual-number-dispute-cases.csv",results)
    result=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),
      original_source_row_observed_machine_candidates=7,
      total_V5_V6_numeric_disputes_source_image_crops_prepared=17,
      visual_image_supported_candidate_amount_lost_last_digit=1,
      item_identifiers_nonstandard_or_split=3,
      page_crop_sha_provenance_verified=True,
      all_seven_rows_need_full_price_contract_business_status=True,
      business_price_publications_modified=0,original_machine_V9_modified=False,
      source_crops_are_assistant_research_evidence_not_authorized_reviewer_approval=True,
      categories=dict(summaries))
    (FOLDER/"V15-7-17-original-source-review-summary.json").write_text(
      json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

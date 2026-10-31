"""V10: verify source-price line geometry on the rendered original PDF image,
cross-check prices against *previously saved* independent PaddleOCR tokens.

Original PDF and OCR machine SQLite are READ ONLY. Pixel ink and OCR agreement
are evidence, not human visual signoff or a claim of full original accuracy.
Creates a fail-closed SHA-verifiable V9 supplement manifest.
"""
import csv,json,sqlite3,hashlib,re
from collections import Counter,defaultdict
from decimal import Decimal
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone
import pymupdf
from PIL import Image,ImageStat
from backend.workbench import v9_queue_store as store

ROOT=store.ROOT
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
OUTPUT=QA/"recovered-three-source-evidence"
EXPECTED={"F0124":166,"F1005":166,"F1006":112}
SRC=QA/"ALL-native-source-unmatched-priced-lines.csv"
DB=BASE/"machine-drafts.sqlite3"

def hashfile(f):
    h=hashlib.sha256()
    with Path(f).open("rb") as x:
        for b in iter(lambda:x.read(1<<20),b""):h.update(b)
    return h.hexdigest()
def norm(t):
    return re.sub(r"[,\s，￥¥]","",str(t or "")).strip()
def same(a,b):
    return norm(a)==norm(b)
def verify_row(words,record):
    sn=record["printed_item_no"]
    anchors=[w for w in words if w[4]==sn]
    # Ordinal can also occur in the long item description; only admit an
    # anchor with strictly increasing aligned numeric columns to its right.
    matches=[]
    fields=[("quantity",record["printed_qty"]),
            ("unit",record["printed_unit"]),
            ("unit_price",record["printed_unit_rate"]),
            ("amount",record["printed_amount"])]
    for anchor in anchors:
        baseline=(anchor[1]+anchor[3])/2
        near=[w for w in words if abs((w[1]+w[3])/2-baseline)<=6.5 and w[0]>anchor[2]]
        previous=anchor[2]
        cells=[]
        for label,token in fields:
            found=[w for w in near if w[0]>=previous+0.2 and same(w[4],token)]
            if not found:break
            w=found[0];cells.append((label,w))
            previous=w[2]
        if len(cells)!=4:continue
        # The final numeric quartet must be separated into four distinct
        # ordered PDF word spans. OCR nearby native render checked downstream.
        if cells[-1][1][2]>5500:continue
        boxes={"printed_ordinal":list(map(float,anchor[:4]))}
        for role,w in cells: boxes[role]=list(map(float,w[:4]))
        matches.append(boxes)
    if len(matches)!=1:
        return None,("PDF_WORD_POSITION_AMBIGUOUS" if len(matches)>1 else "PDF_WORD_POSITION_NOT_FOUND")
    return matches[0],None

def check_ocr(ocr,boxes,page,image_size):
    if not ocr:return {k:False for k in ("quantity","unit_price","amount")},0
    sx=image_size[0]/page.rect.width;sy=image_size[1]/page.rect.height
    rec=ocr.get("rec_texts",[])
    rec_boxes=ocr.get("rec_boxes",[])
    rec_scores=ocr.get("rec_scores",[])
    matches={}; scores=[]
    for field,target in [("quantity",boxes["quantity"]),("unit_price",boxes["unit_price"]),
                         ("amount",boxes["amount"])]:
        txt_target=None
        # The word-box validation already proved target belongs on PDF page.
        # OCR comparison will operate on text from the matching PDF word box,
        # provided by caller (populated in row).
        matches[field]=False
    return matches,0

def run():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    with SRC.open(encoding="utf-8-sig",newline="") as f:
        records=[x for x in csv.DictReader(f) if x["source_id"] in EXPECTED]
    assert dict(Counter(x["source_id"] for x in records))==EXPECTED
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        lookup={(x[0],int(x[1])):(x[2],x[3],x[4],int(x[5]))
                for x in db.execute("""SELECT source_id,page_number,source_sha256,ocr_json,
                         image_path,draft_count FROM machine_page_checkpoint
                         WHERE source_id IN ('F0124','F1005','F1006')""")}
    groups=defaultdict(list)
    for r in records:groups[(r["source_id"],int(r["page"]))].append(r)
    validated=[];review=[];page_evidence=[];risk=Counter()
    by_file=defaultdict(list)
    for key,recs in groups.items():by_file[recs[0]["source_pdf"]].append(key)
    for file,keys in by_file.items():
        expected=records[next(i for i,r in enumerate(records) if r["source_pdf"]==file)]["source_sha"]
        if hashfile(file)!=expected:raise ValueError("SOURCE_PDF_SHA_CHANGED "+file)
        with pymupdf.open(file) as document:
            for sid,page_number in sorted(keys,key=lambda x:x[1]):
                sha,ocr_path,img_path,drafts=lookup[(sid,page_number)]
                if sha!=expected or drafts!=0:raise ValueError("MACHINE_SCOPE_CHANGED")
                pg=document[page_number-1]
                native_words=pg.get_text("words",sort=True)
                pix=pg.get_pixmap(matrix=pymupdf.Matrix(1.8,1.8),alpha=False)
                img=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
                OCR=json.loads(Path(ocr_path).read_text("utf8")) if ocr_path and Path(ocr_path).exists() else {}
                rtexts=OCR.get("rec_texts",[])
                rboxes=OCR.get("rec_boxes",[])
                rsc=OCR.get("rec_scores",[])
                # Previous PaddleOCR tokens are in the machine-rendered JPEG
                # coordinate frame (normally 2x), NOT the fresh 1.8x raster.
                # They must be mapped using that exact stored JPEG size.
                with Image.open(img_path) as machine_image:
                    ocr_scale_x=machine_image.width/pg.rect.width
                    ocr_scale_y=machine_image.height/pg.rect.height
                pagehash=hashlib.sha256(pix.samples).hexdigest()
                counts=Counter()
                for r in groups[(sid,page_number)]:
                    boxes,issue=verify_row(native_words,r)
                    if issue:
                        review.append(dict(**r,check_issue=issue))
                        counts["geometry_failed"]+=1
                        continue
                    q,p,a=[Decimal(norm(r[k])) for k in ("printed_qty","printed_unit_rate","printed_amount")]
                    if abs(q*p-a)>Decimal(".01"):raise ValueError("Source native arithmetic changed")
                    scale_x=img.width/pg.rect.width;scale_y=img.height/pg.rect.height
                    pixel_stats={};ocr_matches={};ocr_conf={}
                    for field,token in (("quantity","printed_qty"),("unit_price","printed_unit_rate"),("amount","printed_amount")):
                        box=boxes[field]
                        cropbox=[max(0,int((box[0]-1)*scale_x)),max(0,int((box[1]-1)*scale_y)),
                                 min(img.width,int((box[2]+1)*scale_x)+1),min(img.height,int((box[3]+1)*scale_y)+1)]
                        if cropbox[2]<=cropbox[0] or cropbox[3]<=cropbox[1]:raise ValueError("Native word box out of bounds")
                        tile=img.crop(tuple(cropbox)).convert("L")
                        stat=ImageStat.Stat(tile)
                        pixel_stats[field]={"stddev":round(stat.stddev[0],3),
                             "min":tile.getextrema()[0],"bbox":cropbox}
                        ymid=(box[1]+box[3])/2
                        xmid=(box[0]+box[2])/2
                        matched=[]
                        for i,(text,ocrbox) in enumerate(zip(rtexts,rboxes)):
                            if not same(text,r[token]):continue
                            x0,y0,x1,y1=map(float,ocrbox[:4])
                            if abs(((x0+x1)/2)/ocr_scale_x-xmid)<max(6,(box[2]-box[0])*.65) and (
                                abs(((y0+y1)/2)/ocr_scale_y-ymid)<7.0):
                                matched.append(i)
                        ocr_matches[field]=bool(matched)
                        ocr_conf[field]=round(max([float(rsc[i]) for i in matched],default=0),3)
                    # Rendered original ink evidence: non-flat crop, nonwhite pixels;
                    # numeric tokens confirmed independently in prior saved OCR JSON.
                    ink=all(p["stddev"]>5 and p["min"]<165 for p in pixel_stats.values())
                    two_price_ocr=ocr_matches["unit_price"] and ocr_matches["amount"]
                    passed=ink and two_price_ocr
                    rkey=(r["printed_item_no"],r["printed_qty"],r["printed_unit"],r["printed_unit_rate"],r["printed_amount"])
                    # Write a short evidence crop for manual recheck, same row baseline.
                    top=max(0,min(v[1] for v in boxes.values())-13)
                    bottom=min(pg.rect.height,max(v[3] for v in boxes.values())+13)
                    left=max(0,boxes["printed_ordinal"][0]-6)
                    right=min(pg.rect.width,boxes["amount"][2]+8)
                    clip=img.crop((int(left*scale_x),int(top*scale_y),
                                   int(right*scale_x),int(bottom*scale_y)))
                    rowfinger=hashlib.sha256(r["source_text_line"].encode("utf8")).hexdigest()[:12]
                    cropname=f"{sid}-p{page_number:03d}-item{re.sub('[^0-9.]','_',r['printed_item_no'])}-{rowfinger}.jpg"
                    dest=OUTPUT/cropname
                    clip.save(dest,format="JPEG",quality=87)
                    evidence=dict(source_id=sid,page=page_number,source_sha256=sha,
                         source_file=file,source_render_pixel_sha256=pagehash,
                         page_size=[round(pg.rect.width,3),round(pg.rect.height,3)],
                         native_boxes=boxes,cell_raster_ink=pixel_stats,
                         reused_ocr_text_matches=ocr_matches,reused_ocr_confidence=ocr_conf,
                         ocr_json_sha256=hashfile(ocr_path) if ocr_path else None,
                         row_crop=str(dest),row_crop_sha256=hashfile(dest),
                         numeric_fields_ocr_double_checked=two_price_ocr,
                         original_render_numeric_boxes_ink_detected=ink,
                         has_original_image_automatic_pixel_and_ocr_evidence=passed,
                         reviewer_original_image_checked=False,
                         independent_human_readback=False,
                         source_line_reference=r["source_text_line"],
                         source_proof_scope="native printed line + raster ink + previously saved OCR matching numbers",
                         source_item_stage="MACHINE_RECOVERY_CANDIDATE_NOT_CONFIRMED")
                    item=dict(version="V10_NATIVE_IMAGE_AND_SAVED_OCR_CROSSCHECK_01",
                        source_id=sid,source_pdf_page=page_number,printed_ordinal=r["printed_item_no"],
                        item_name=r["printed_item_name"],specification="",unit=r["printed_unit"],
                        quantity=r["printed_qty"],unit_price=r["printed_unit_rate"],amount=r["printed_amount"],
                        source_sha256=sha,source_pdf_path=file,source_evidence=evidence,
                        independent_original_native_text_matched=True,
                        original_pdf_native_line=r["source_text_line"],
                        original_scanned_image_not_machine_readable=False,
                        item_name_visual_review_required=True,unit_visual_review_required=True,
                        tax_basis="",price_stage="",supply_mode="",approval_status="V9_REVIEW_REQUIRED")
                    if passed:
                        validated.append(item);counts["strong_source_evidence"]+=1
                    else:
                        review.append(dict(**r,check_issue="IMAGE_INK_OR_SAVED_OCR_NUMERIC_UNVERIFIED",
                             proof=evidence))
                        counts["needs_ocr_visual_review"]+=1
                page_evidence.append(dict(source_id=sid,page=page_number,
                    source_pdf_sha=sha,render_pixel_sha256=pagehash,
                    native_source_priced_lines=len(groups[(sid,page_number)]),
                    proof_counts=dict(counts)))
                print("SOURCE_PAGE",sid,page_number,dict(counts),flush=True)
    # Printed numbering can restart within sections on the same page.
    # Preserve the exact source line as part of stable identity.
    stable=[(r["source_id"],r["source_pdf_page"],r["printed_ordinal"],
             hashlib.sha256(r["original_pdf_native_line"].encode("utf8")).hexdigest())
            for r in validated]
    if len(stable)!=len(set(stable)):
        raise ValueError("DUPLICATE_SAME_SOURCE_PRINTED_LINE")
    if len(validated)+len(review)!=444:
        raise ValueError("SOURCE_ROW_RECONCILIATION_COUNT_CHANGED")
    manifest=dict(version="V10_3_PDF_AUTOMATIC_IMAGE_OCR_CROSSCHECK_01",
         generated_utc=datetime.now(timezone.utc).isoformat(),
         total_source_native_candidates=len(records),source_counts=EXPECTED,
         image_ocr_compared_rows=len(validated)+len(review),
         independently_evidenced_provisional_records=len(validated),
         requires_further_review=len(review),verified_page_count=len(page_evidence),
         source_documents=sorted(EXPECTED),page_evidence=page_evidence,
         original_source_not_modified=True,machine_db_not_modified=True,
         automatic_image_word_position_and_ink_test_not_human_visual_signoff=True,
         source_stage_only_no_formal_business_approval=True,
         candidates=validated,unresolved=review)
    target=QA/"three-pdf-original-image-ocr-recovery-manifest.json"
    temp=target.with_suffix(".tmp")
    temp.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(target)
    print("RESULT",json.dumps({k:manifest[k] for k in
       ("total_source_native_candidates","image_ocr_compared_rows",
        "independently_evidenced_provisional_records","requires_further_review",
        "verified_page_count")},ensure_ascii=False))
if __name__=="__main__":run()

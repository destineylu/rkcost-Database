"""V14 reconcile first-OCR zero-draft price triples against V9 + V12/13 evidence.

SHA-verify source PDF and original saved JPEG for 381 positive pages.
Distinguish numerical-match/ambiguous from apparently novel triples; a
novel numerical triple is NOT yet a verified missing BOQ line.
Store separate immutable evidence CSV; no OCR/V9/Registry writes.
"""
from __future__ import annotations
import csv,json,sqlite3,hashlib
from pathlib import Path
from collections import defaultdict,Counter
from decimal import Decimal
from datetime import datetime,timezone
from contextlib import closing

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
MACHINE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/machine-drafts.sqlite3"
V9=ROOT/"runtime/registry/v9-human-review/queue.sqlite3"
DB=QA/"v14-zero-draft-1501-geometry/v14-geometry-checkpoint.sqlite3"
OUT=QA/"v14-zero-draft-1501-geometry"
def digest(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda:f.read(1<<20),b""):h.update(b)
    return h.hexdigest()
def value(x):return Decimal(str(x).replace(",","").replace("¥","").strip())
def csvfile(path,rows):
    if not rows:raise ValueError("No V14 source triplets")
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        c=csv.DictWriter(f,fieldnames=list(rows[0]))
        c.writeheader();c.writerows(rows)
    tmp.replace(path)
def run():
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        allpages=db.execute("SELECT page_key,source_sha,source_id,page_number,candidate_count,evidence_json FROM page_checks").fetchall()
    if len(allpages)!=1501:raise ValueError("1,501 first-stage page evidence not ready")
    with closing(sqlite3.connect("file:"+MACHINE.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        checkpoint={x[0]:x[1:] for x in db.execute("""
          SELECT c.page_key,d.source_path,c.image_path,c.image_sha256,
             c.ocr_json,c.source_sha256,c.draft_count
          FROM machine_page_checkpoint c JOIN source_documents d ON d.sha=c.source_sha256
          WHERE c.draft_count=0
        """)}
    with closing(sqlite3.connect("file:"+V9.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        baseline=db.execute("SELECT source_sha,page,category,current_json,original_json FROM items").fetchall()
    old=defaultdict(list)
    for sha,page,category,current,original in baseline:
        if category!="recovered":continue
        r=json.loads(current);o=json.loads(original)
        try:
            match=(value(r["quantity"]),value(r["unit_price"]),value(r["amount"]))
        except Exception:continue
        data=o.get("source_evidence") or {}
        baseline_y=(data.get("row_baseline_in_OCR_image_pixels")
                    or data.get("row_baseline") or data.get("printed_row_baseline_y"))
        try:baseline_y=float(baseline_y)
        except (ValueError,TypeError):baseline_y=None
        old[(sha,int(page),match)].append(dict(version=o.get("version",""),
                            key=o.get("row_evidence_key",""),baseline_y=baseline_y))
    result=[];hash_sources={};hash_images={};counts=Counter()
    for key,sha,sid,page,n,raw in allpages:
        if not n:continue
        original=checkpoint.get(key)
        if not original:raise ValueError("Source checkpoint missing")
        pdf,jpg,jpg_sha,ocr,compare_sha,draft_count=original
        if sha!=compare_sha or draft_count!=0:
            raise ValueError("Primary machine source changed")
        if pdf not in hash_sources:
            if digest(pdf)!=sha:raise ValueError("Original PDF source SHA changed")
            hash_sources[pdf]=sha
        if jpg not in hash_images:
            if digest(jpg)!=jpg_sha:raise ValueError("Original OCR JPG SHA changed")
            hash_images[jpg]=jpg_sha
        page_result=json.loads(raw)
        if page_result["candidate_count"]!=n:raise ValueError("V14 page candidate count mismatch")
        for proposal in page_result["candidate_rows"]:
            triple=tuple(value(proposal[x]) for x in ("quantity","unit_price","printed_amount"))
            found=old.get((sha,int(page),triple),[])
            if len(found)>1:
                state="NUMERIC_TRIPLE_AMBIGUOUS_MULTIPLE_V9_ITEMS"
            elif len(found)==1:
                state="NUMERIC_TRIPLE_MATCHES_EXISTING_V9_CANDIDATE"
            else:
                state="NUMERIC_TRIPLE_NOT_IN_CURRENT_V9_NEEDS_INDEPENDENT_OCR"
            bbox=json.loads(proposal["numeric_box_json"])
            row_key=hashlib.sha256((sha+"|"+str(page)+"|"+json.dumps(bbox,sort_keys=True)+
                                   "|"+str(triple)).encode("utf8")).hexdigest()[:22]
            data=dict(source_id=sid,source_pdf_page=int(page),source_sha256=sha,
                source_pdf_path=pdf,original_image_path=jpg,original_image_sha256=jpg_sha,
                primary_OCR_json=ocr,page_key=key,v14_row_evidence_key=row_key,
                candidate_status=state,
                primary_OCR_quantity=proposal["quantity"],
                primary_OCR_unit_price=proposal["unit_price"],
                primary_OCR_amount=proposal["printed_amount"],
                primary_OCR_amount_product=proposal["computed_amount"],
                primary_OCR_numeric_min_confidence=proposal["numeric_ocr_min_confidence"],
                qty_unit_amount_numeric_boxes_json=proposal["numeric_box_json"],
                OCR_approximate_row_y=proposal["row_y"],
                nearby_item_name_and_code_OCR_fragments=proposal["OCR_nearby_left_text"],
                primary_OCR_table_headers_json=proposal["header_json"],
                V9_numeric_matches_count=len(found),
                full_original_PDF_original_image_line_census_done=False,
                independent_PP_OCRv6_numeric_readback_done=False,
                can_enter_formal_price_library=False)
            result.append(data)
            counts[state]+=1
    if len(result)!=1484 or len({x["v14_row_evidence_key"] for x in result})!=1484:
        raise ValueError("V14 duplicate candidate identity or count drift")
    result.sort(key=lambda x:(x["candidate_status"],x["source_id"],
                         x["source_pdf_page"],float(x["OCR_approximate_row_y"])))
    csvfile(OUT/"v14-1484-primary-ocr-price-triples-reconciled.csv",result)
    unresolved=[x for x in result if x["candidate_status"]=="NUMERIC_TRIPLE_NOT_IN_CURRENT_V9_NEEDS_INDEPENDENT_OCR"]
    if not unresolved:raise ValueError("No novel OCR price rows to evaluate")
    csvfile(OUT/"v14-novel-price-triples-awaiting-second-ocr.csv",unresolved)
    summary=dict(utc=datetime.now(timezone.utc).isoformat(),
        original_zero_machine_draft_pages_checked=1501,
        primary_OCR_arithmetic_compatible_price_triples=1484,
        source_page_positive=381,
        PDF_source_count_sha_verified=len(hash_sources),
        PDF_rendered_image_SHA_verified=len(hash_images),
        comparison_with_current_V9_machine_recovery_counter=dict(counts),
        apparent_price_triples_not_in_V9=len(unresolved),
        important_novel_is_not_independently_source_verified=True,
        V9_price_amounts_were_not_changed=True,
        source_PDF_originals_not_modified=True,
        next_required="PP-OCRv6 readback of rate/amount/quantity with source visual row identity",
        original_invoice_contract_tax_stage_not_checked=True)
    (OUT/"v14-1484-reconciliation-summary.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

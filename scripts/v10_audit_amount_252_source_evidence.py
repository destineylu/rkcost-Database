"""Assess all 252 full-corpus arithmetic mismatches with source PDF/OCR evidence.

Differentiate plausible unit-rate rounding from item/price binding failure.
Never derive an authoritative correction by multiplying machine values.
Writes an isolated page-grouped review queue and all source evidence flags.
"""
from __future__ import annotations
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import csv,json,re,sqlite3,hashlib
import pymupdf

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
SOURCE_CSV=QA/"independent-row-errors-and-missing-fields.csv"
DB=BASE/"machine-drafts.sqlite3"
def dec(value):
    try:
        return Decimal(str(value or "").replace(",","").replace("¥","").strip())
    except Exception:return None
def norm(s):
    v=dec(s)
    if v is None:return None
    return format(v.quantize(Decimal(".01")),"f")
def writetable(p,rows):
    temp=p.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    temp.replace(p)
def main():
    with SOURCE_CSV.open(encoding="utf-8-sig",newline="") as f:
        raw=[x for x in csv.DictReader(f) if "P0_STRICT_AMOUNT_DIFFERENCE" in x["risk"]]
    if len(raw)!=252 or len({x["draft_id"] for x in raw})!=252:
        raise ValueError("Independent 252 mismatches changed")
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        lookup={r["draft_id"]:dict(r) for r in db.execute("""
         select r.draft_id,r.source_id,r.page_number,r.source_sha256,r.evidence_json,
                r.arithmetic_status,c.ocr_json,c.image_path,d.source_path
         from machine_row_drafts r join machine_page_checkpoint c on r.page_key=c.page_key
         join source_documents d on d.sha=r.source_sha256
         where r.arithmetic_status in ('MISMATCH','INVALID_NUMBER','PASS','NOT_EVALUATED')
        """) if r["draft_id"] in {x["draft_id"] for x in raw}}
    if len(lookup)!=252:raise ValueError("No complete original evidence lookup")
    # Existing V9 original anomalous records are already in queue; don't duplicate.
    from backend.workbench import v9_queue_store as v9
    prior={r["original"].get("draft_id") for r in v9.listing(category="amount_anomaly")}
    src_cache={}
    page_cache={}
    out=[]
    counts=Counter()
    for n,r in enumerate(raw,1):
        row=lookup[r["draft_id"]]
        src=row["source_path"];sha=row["source_sha256"]
        if src not in src_cache:
            h=hashlib.sha256()
            with Path(src).open("rb") as f:
                for b in iter(lambda:f.read(1<<20),b""):h.update(b)
            if h.hexdigest()!=sha:
                raise ValueError("Original source SHA mismatch for "+row["source_id"])
            src_cache[src]=True
        k=(sha,row["page_number"])
        if k not in page_cache:
            with pymupdf.open(src) as pdf:
                p=pdf[row["page_number"]-1]
                # Original text is a page-wide clue, not a row-specific binding.
                text=p.get_text("words",sort=True)
                page_cache[k]={str(w[4]).strip() for w in text}
        words=page_cache[k]
        OCR={}
        if row["ocr_json"] and Path(row["ocr_json"]).exists():
            try:OCR=json.loads(Path(row["ocr_json"]).read_text("utf8"))
            except (OSError,ValueError):OCR={}
        otexts=set(OCR.get("rec_texts") or [])
        q,p,a=(dec(r[field]) for field in ("quantity","unit_price","printed_machine_amount"))
        if any(x is None for x in (q,p,a)):raise ValueError("Strict difference requires numeric machine fields")
        expected=q*p;delta=a-expected;abs_delta=abs(delta)
        rounded_bound=abs(q)*Decimal(".005")+Decimal(".01")
        rawtxt=str(r["printed_machine_amount"] or "")
        multi=bool(re.search(r"\d\s+\d",rawtxt))
        machine2=norm(a);expected2=norm(expected)
        native_machine=any(norm(t)==machine2 for t in words if dec(t) is not None)
        native_expected=any(norm(t)==expected2 for t in words if dec(t) is not None)
        ocr_machine=any(norm(t)==machine2 for t in otexts if dec(t) is not None)
        ocr_expected=any(norm(t)==expected2 for t in otexts if dec(t) is not None)
        # Only page-level evidence, never automatic source-row correction.
        if multi:label="P0_OCR_MULTI_NUMBER_BINDING"
        elif abs_delta<=rounded_bound:
            label="P2_PRINTED_RATE_ROUNDING_PLAUSIBLE"
        elif native_machine and not native_expected:
            label="P1_PAGE_NATIVE_HAS_MACHINE_AMOUNT"
        elif native_expected and not native_machine:
            label="P1_PAGE_NATIVE_HAS_CALCULATED_AMOUNT"
        elif ocr_machine and not ocr_expected:
            label="P1_PAGE_OCR_HAS_MACHINE_AMOUNT"
        elif ocr_expected and not ocr_machine:
            label="P1_PAGE_OCR_HAS_CALCULATED_AMOUNT"
        else:label="P0_SOURCE_AMOUNT_NOT_INDEPENDENTLY_BOUND"
        evidence=json.loads(row["evidence_json"])
        bbox=evidence.get("row_bbox")
        entry=dict(source_id=row["source_id"],source_pdf_page=row["page_number"],
          draft_id=r["draft_id"],source_sha256=sha,source_file=src,
          current_item_name=r["item_name"],unit=r["unit"],quantity=r["quantity"],
          machine_unit_rate=r["unit_price"],
          machine_amount=r["printed_machine_amount"],
          machine_multiplication_result=str(expected),
          delta_machine_amount_minus_product=str(delta),
          rounding_maximum_from_two_decimal_unit_price=str(rounded_bound),
          absolute_difference=str(abs_delta),review_priority=label,
          appears_in_existing_v9_anomaly=str(r["draft_id"] in prior).upper(),
          original_native_pdf_page_has_machine_amount=str(native_machine).upper(),
          original_native_pdf_page_has_calculated_amount=str(native_expected).upper(),
          previous_ocr_page_has_machine_amount=str(ocr_machine).upper(),
          previous_ocr_page_has_calculated_amount=str(ocr_expected).upper(),
          row_bbox_from_parser=json.dumps(bbox) if bbox else "",
          original_field_binding_method=str(evidence.get("method") or evidence.get("source_type") or ""),
          proposed_authoritative_corrected_amount="",
          corrected_value_not_authorized=True,
          source_page_image_not_human_reviewed=True)
        counts[label]+=1;out.append(entry)
        if n%60==0:print("AMOUNT_252_PROGRESS",n,flush=True)
    weight={
       "P0_OCR_MULTI_NUMBER_BINDING":0,
       "P0_SOURCE_AMOUNT_NOT_INDEPENDENTLY_BOUND":1,
       "P1_PAGE_NATIVE_HAS_MACHINE_AMOUNT":2,
       "P1_PAGE_NATIVE_HAS_CALCULATED_AMOUNT":2,
       "P1_PAGE_OCR_HAS_MACHINE_AMOUNT":3,
       "P1_PAGE_OCR_HAS_CALCULATED_AMOUNT":3,
       "P2_PRINTED_RATE_ROUNDING_PLAUSIBLE":4}
    out.sort(key=lambda e:(weight[e["review_priority"]],-abs(Decimal(e["absolute_difference"])),e["source_id"],int(e["source_pdf_page"])))
    grouped=defaultdict(list)
    for r in out:grouped[(r["source_id"],r["source_pdf_page"])].append(r)
    batches=[]
    for (sid,pg),a in grouped.items():
        batches.append(dict(source_id=sid,page=pg,rows=len(a),
            high_risk=sum(x["review_priority"].startswith("P0") for x in a),
            original_pdf_path=a[0]["source_file"],
            maximum_abs_amount_difference=str(max(Decimal(x["absolute_difference"]) for x in a)),
            machine_only_incorrect_values_not_auto_overwritten=True,
            original_page_requires_visual_comparison=True))
    batches.sort(key=lambda b:(-b["high_risk"],-b["rows"],-Decimal(b["maximum_abs_amount_difference"])))
    writetable(QA/"ALL-252-amount-difference-source-evidence.csv",out)
    writetable(QA/"AMOUNT-252-source-page-batches.csv",batches)
    summary=dict(created_utc=datetime.now(timezone.utc).isoformat(),
         total_independent_arithmetic_differences=len(out),
         distinct_sources=len(src_cache),distinct_source_pages=len(batches),
         overlapping_previous_v9_17=sum(x["appears_in_existing_v9_anomaly"]=="TRUE" for x in out),
         distinct_unstaged_arithmetic_cases=sum(x["appears_in_existing_v9_anomaly"]=="FALSE" for x in out),
         evidence_classes=dict(counts),
         original_pdf_sha_verified_sources=len(src_cache),
         arithmetic_mismatch_not_automatically_corrected=True,
         original_pdf_page_numeric_hits_not_equal_per_row_human_readback=True,
         machine_db_unmodified=True,official_prices_published=0)
    dest=QA/"amount-252-source-evidence-summary.json"
    dest.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

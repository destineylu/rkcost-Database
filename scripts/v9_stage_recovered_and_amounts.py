"""Stage V9 recovered BOQ candidates + independent money anomaly review.

Reads live SQLite in mode=ro and the original SHA-frozen PDF; writes ONLY
new, timestamped evidence under v9-isolated-audit-20261018. No price approval,
no repair to source checkpoint and no modification to the eight frozen parser
files, blind100, or formal unit-price registry.
"""
from __future__ import annotations
import csv
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sqlite3
import pymupdf

from run_pdf_corpus_full import DATA, ROOT, sources, sha256
from v9_bilingual_price_grid import parse, number

LIVE=DATA/"machine-all-14265-bulk-20261017"
DB=LIVE/"machine-drafts.sqlite3"
OUT=DATA/"v9-isolated-audit-20261018"
PAGES=[3,4,6]
MONEY_ERROR={"MISMATCH","INVALID_NUMBER"}

def verified_maintenance_frequency_factor(sid,qty,rate,amt,evidence):
    """Resolve ONLY source-evidenced maintenance-frequency arithmetic.

    No inferred multiplier from amount/quantity. This source format prints
    an explicit count in the adjacent column 10, between equipment count
    column 9 and rate column 11. The detector cannot modify price values.
    """
    if sid!="F3053" or not evidence:
        return None
    try:
        obj=json.loads(evidence)
        cells=obj["cells"]
        bindings=obj["column_binding"]
        headers=obj["header_cells"]
        if (obj.get("method")!="PYMUPDF_PRINTED_HEADER" or
            bindings.get("quantity") not in (3,9) or
            bindings.get("unit_price")!=11 or
            bindings.get("amount")!=12 or
            len(cells)<13 or not headers or len(headers[0])<13):
            return None
        q,f,p,a=[number(cells[k]) for k in (9,10,11,12)]
        if None in (q,f,p,a) or not (f>1 and f<=24 and f==f.to_integral_value()):
            return None
        if (q!=number(qty) or p!=number(rate) or a!=number(amt)):
            return None
        # Page 5 explicitly binds a printed equipment-count cell in col3
        # while the same numeric quantity is repeated in col9. Check both.
        if bindings.get("quantity")==3 and not re.fullmatch(
                re.escape(str(cells[9]))+r"\D{1,6}",str(cells[3]).strip()):
            return None
        if abs(q*f*p-a)>Decimal("0.01"):
            return None
        return dict(frequency=str(f),frequency_column=10,
             printed_frequency_header=str(headers[0][10]),
             printed_qty_column=9,header_bound_qty_column=bindings["quantity"],
             printed_rate_column=11,
             printed_amount_column=12,
             validated_formula="quantity * printed_frequency * printed_unit_price",
             source_evidence="original_native_table_cells")
    except (TypeError,ValueError,KeyError,IndexError):
        return None

def csv_write(path,rows,cols):
    with path.open("x",newline="",encoding="utf-8-sig") as f:
        w=csv.DictWriter(f,fieldnames=cols,extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

def source_native_line(lines,candidate):
    prefix=candidate["printed_ordinal"]
    hits=[x.strip() for x in lines if re.match(r"^"+re.escape(prefix)+r"\s",x.strip())]
    if len(hits)!=1:return None
    line=hits[0]
    # Native PDF independently must contain ALL four individually-bound OCR
    # fields. Do not use mathematics to fill in a missing PDF token.
    norm=lambda s:s.replace(",","").replace(" ","").lower()
    if not all(norm(v) in norm(line) for v in (
        candidate["quantity"],candidate["unit"],
        candidate["unit_price"],candidate["amount"])):
        return None
    return line

def price_anomalies():
    results=[]
    with closing(sqlite3.connect(f"file:{DB.resolve().as_posix()}?mode=ro",
                                 uri=True,timeout=30)) as db:
        cur=db.execute("""select draft_id,source_id,page_number,item_name,unit,
                   quantity,unit_price,amount,arithmetic_status,review_status,
                   page_key,source_sha256,evidence_json
                   from machine_row_drafts
                   where arithmetic_status in ('MISMATCH','INVALID_NUMBER')
                   order by source_id,page_number,row_index""")
        for (draft_id,sid,page,name,unit,qty,rate,amt,status,review,pkey,sha,evidence) in cur:
            factor_evidence=verified_maintenance_frequency_factor(
                sid,qty,rate,amt,evidence)
            numeric=[number(v) for v in (qty,rate,amt)]
            if None in numeric:
                if any("by client" in str(v).lower() for v in (qty,rate,amt)):
                    kind="NONPRICED_BY_CLIENT_REVIEW"
                elif any(len(re.findall(r"[-+]?\d[\d,]*(?:\.\d+)?",str(v)))>1
                         for v in (qty,rate,amt)):
                    kind="OCR_MULTIPLE_NUMBERS_IN_ONE_CELL"
                else:
                    kind="INVALID_OR_NONNUMERIC_PRINTED_FIELD"
                delta=""
                expected=""
            else:
                q,p,a=numeric;expected=str(q*p);d=a-q*p;delta=str(d)
                if factor_evidence is not None:
                    kind="EXPLICIT_PRINTED_FREQUENCY_FACTOR_MATCH"
                elif abs(d)<=Decimal("0.05"):
                    kind="SMALL_ROUNDING_DIFFERENCE"
                elif abs(d)<=Decimal("1"):
                    kind="SMALL_AMBIGUOUS_DIFFERENCE"
                elif abs(d)<=Decimal("100"):
                    kind="PRICE_ROW_MISMATCH_MEDIUM"
                else:
                    kind="PRICE_ROW_MISMATCH_LARGE"
            results.append(dict(draft_id=draft_id,source_id=sid,
                source_sha256=sha,page=page,page_key=pkey,item_name=name,
                unit=unit,quantity=qty,unit_price=rate,printed_amount=amt,
                expected_amount=expected,delta_amount=delta,kind=kind,
                printed_frequency_evidence=json.dumps(
                    factor_evidence,ensure_ascii=False) if factor_evidence else "",
                machine_arithmetic_status=status,
                machine_review_status=review,
                review_decision="PENDING_SOURCE_IMAGE_VERIFICATION",
                corrected_quantity="",corrected_rate="",corrected_amount="",
                source_image_checked=False,formal_price_approved=False))
    order={"PRICE_ROW_MISMATCH_LARGE":0,"OCR_MULTIPLE_NUMBERS_IN_ONE_CELL":1,
           "INVALID_OR_NONNUMERIC_PRINTED_FIELD":2,"PRICE_ROW_MISMATCH_MEDIUM":3,
           "SMALL_AMBIGUOUS_DIFFERENCE":4,"SMALL_ROUNDING_DIFFERENCE":5,
           "NONPRICED_BY_CLIENT_REVIEW":6,
           "EXPLICIT_PRINTED_FREQUENCY_FACTOR_MATCH":7}
    results.sort(key=lambda r:(order.get(r["kind"],7),r["source_id"],r["page"]))
    return results

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    src=next(s for s in sources().values() if "F0077" in s["aliases"])
    pdf=ROOT/src["rel"]
    if sha256(pdf)!=src["sha"]:
        raise RuntimeError("F0077 source PDF SHA mismatch")
    with closing(sqlite3.connect(f"file:{DB.resolve().as_posix()}?mode=ro",
                                 uri=True,timeout=30)) as db:
        if db.execute("pragma quick_check").fetchone()[0]!="ok":
            raise RuntimeError("Live SQLite corrupted")
        if db.execute("select count(*) from machine_row_drafts where draft_status!='MACHINE_DRAFT'").fetchone()[0]:
            raise RuntimeError("Unexpected approved prices")
        checkpoints={}
        for p in PAGES:
            checkpoints[p]=db.execute(
                "select status,draft_count,ocr_json,image_path,image_sha256 "
                "from machine_page_checkpoint where page_key=?",
                (f"{src['sha']}:{p}",)).fetchone()
        assert all(c and c[1]==0 and c[0]=="REVIEW_REQUIRED" for c in checkpoints.values())
    allrows=[]
    audits={}
    with pymupdf.open(pdf) as doc:
        for page in PAGES:
            checkpoint=checkpoints[page]
            ocrpath=Path(checkpoint[2])
            if not ocrpath.is_file():raise FileNotFoundError(ocrpath)
            data=json.loads(ocrpath.read_text(encoding="utf8"))
            candidates,audit=parse(data,source_sha256=src["sha"],
                                   source_id="F0077",page_number=page)
            lines=doc[page-1].get_text("text",sort=True).splitlines()
            matched=[]
            for cand in candidates:
                orig=source_native_line(lines,cand)
                if orig is None:
                    raise RuntimeError("Source native independent row validation failed "+
                                       str((page,cand["printed_ordinal"])))
                evidence=dict(cand,source_pdf_path=str(pdf),
                    source_pdf_page=page,source_pdf_sha256=src["sha"],
                    OCR_json_path=str(ocrpath),ocr_json_sha256=sha256(ocrpath),
                    original_pdf_native_line=orig,
                    two_independent_text_layers_agree=True,
                    existing_machine_drafts=0,
                    engineer_approved=False)
                matched.append(evidence)
            allrows.extend(matched)
            audits[page]=dict(audit,independently_native_matched=len(matched),
                              image_verified_for_this_turn=(page==4),
                              extracted_machine_rows=0)
    audit_prev=json.loads((LIVE/"quality-surveillance/source-image-evidence/F0077-page04-confirmed-missing-rows.json").read_text(encoding="utf8"))
    expected_map={i["printed_item_number"]:(i["quantity"],i["unit_price"],i["printed_amount"])
                  for i in audit_prev["source_visual_line_items"]}
    page4=[r for r in allrows if r["source_pdf_page"]==4]
    if len(page4)!=14 or set(expected_map)!={r["printed_ordinal"] for r in page4}:
        raise RuntimeError("V9 page4 candidates not identical to historical source-image audit")
    for r in page4:
        q,p,a=expected_map[r["printed_ordinal"]]
        if tuple(number(x) for x in (r["quantity"],r["unit_price"],r["amount"])) != (
                number(q),number(p),number(a)):
            raise RuntimeError("Printed P4 source-visual price disagreement")
    if len(allrows)<30:
        raise RuntimeError("Below minimum expected isolated recoveries")
    issues=price_anomalies()
    ts=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    rows_json=OUT/f"v9-recovery-{ts}.json"
    anomaly_csv=OUT/f"money-issues-{ts}.csv"
    rows_csv=OUT/f"recovered-item-candidates-{ts}.csv"
    report=OUT/f"v9-report-{ts}.json"
    report_data=dict(
       stage="ISOLATED_V9_CANDIDATES_REQUIRE_REVIEW",
       generated_utc=datetime.now(timezone.utc).isoformat(),
       source_id="F0077",page_numbers=PAGES,
       source_sha256=src["sha"],
       total_corroborated_line_candidates=len(allrows),
       page_counts={str(p):audit["independently_native_matched"] for p,audit in audits.items()},
       visually_confirmed_p4=14,
       zero_original_machine_drafts_for_analyzed_pages=True,
       OCR_and_native_printed_values_independently_agree=True,
       formal_price_approved=0,live_machine_db_modified=False,
       machine_amount_issue_count=len(issues),
       money_issue_groups={group:sum(row["kind"]==group for row in issues)
                           for group in sorted({r["kind"] for r in issues})},
       original_pdf_ocr_unchanged=True,
       outputs=dict(recovered_json=str(rows_json),recovered_csv=str(rows_csv),
                    amount_issues=str(anomaly_csv),report_json=str(report)),
       by_page_audit=audits)
    rows_json.write_text(json.dumps(allrows,ensure_ascii=False,indent=2),encoding="utf8")
    csv_write(rows_csv,[dict(source_id=r["source_id"],page=r["source_pdf_page"],
             ordinal=r["printed_ordinal"],name=r["item_name"],unit=r["unit"],
             quantity=r["quantity"],rate=r["unit_price"],amount=r["amount"],
             arithmetic=r["arithmetic_status"],pdf_sha256=r["source_sha256"],
             original_pdf_native_line=r["original_pdf_native_line"],
             source_json=r["OCR_json_path"],
             state="CANDIDATE_AWAITING_HUMAN_VERIFICATION") for r in allrows],
             ["source_id","page","ordinal","name","unit","quantity","rate","amount",
              "arithmetic","pdf_sha256","original_pdf_native_line","source_json","state"])
    csv_write(anomaly_csv,issues,list(issues[0]) if issues else
              ["draft_id","source_id","page","kind","review_decision"])
    report.write_text(json.dumps(report_data,ensure_ascii=False,indent=2),encoding="utf8")
    tmp=OUT/"latest-v9-summary.tmp"
    tmp.write_text(json.dumps(report_data,ensure_ascii=False,indent=2),encoding="utf8")
    os.replace(tmp,OUT/"latest-v9-summary.json")
    print(json.dumps(report_data,ensure_ascii=False,indent=2))

if __name__=="__main__":
    run()

"""V12 complete 900-case reconciliation: exported 606 eligible + 294 held.

No modifications to source, machine OCR, V9 record states, or formal Registry.
Keep grouped hold pages including pages with zero eligible machine candidates.
"""
from __future__ import annotations
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter,defaultdict
from scripts.v12_stage_606_boq_candidates import ROOT,QA,RECON,manifest_items
import csv,json
def write_csv(path,rows):
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    temp.replace(path)
def run():
    with RECON.open("r",encoding="utf-8-sig",newline="") as f:allrows=list(csv.DictReader(f))
    chosen={r["original"]["row_evidence_key"] for r in manifest_items()}
    if len(allrows)!=900 or len(chosen)!=606:raise ValueError("Bad reconciliation baseline")
    approved=[];held=[]
    reasons=Counter()
    for r in allrows:
        if r["row_evidence_key"] in chosen:
            r["V12_STATUS"]="MACHINE_SOURCE_CANDIDATE_IN_V9_PENDING"
            approved.append(r)
        else:
            reason=[]
            if len(r["printed_item_code"])!=12:reason.append("ITEM_CODE_INCOMPLETE_OR_TRUNCATED")
            if not r["source_bound_item_name"]:reason.append("SOURCE_NAME_NOT_LOCATABLE")
            if not r["source_bound_unit"]:reason.append("UNIT_OCR_UNRELIABLE_OR_MISSING")
            if r["numeric_ocr_source_and_rendering_strong"]!="TRUE":
                reason.append("NUMERIC_OCR_AND_COLUMN_EVIDENCE_BELOW_THRESHOLD")
            if r["source_name_ocr_confidence"] and float(r["source_name_ocr_confidence"])<.83:
                reason.append("NAME_OCR_CONFIDENCE_BELOW_THRESHOLD")
            if r["staging_ready_MACHINE_ONLY"]!="TRUE":
                reason.append("ROW_NAME_LOCATION_OR_PROVENANCE_AMBIGUOUS")
            if not reason:raise ValueError("Unclassified V12 held source OCR row")
            r["V12_STATUS"]="SOURCE_OCR_NEEDS_MORE_EVIDENCE_NOT_IN_V9"
            r["V12_HOLD_REASONS"]=";".join(reason)
            for z in set(reason):reasons[z]+=1
            held.append(r)
    if len(approved)!=606 or len(held)!=294:
        raise ValueError("V12 held/staged consistency changed")
    priority=lambda r:(-int(r["numeric_ocr_source_and_rendering_strong"]=="TRUE"),
               r["source_id"],int(r["source_pdf_page"]),float(r["printed_row_baseline_y"]))
    held.sort(key=priority)
    write_csv(QA/"V12-294-HOLD-NAME-UNIT-CODE-OR-PROVENANCE.csv",held)
    groups=defaultdict(list)
    for r in allrows:
        key=(r["source_id"],int(r["source_pdf_page"]),r["source_sha256"])
        groups[key].append(r)
    pages=[]
    for (sid,page,sha),records in groups.items():
        done=[r for r in records if r["row_evidence_key"] in chosen]
        waiting=[r for r in records if r["row_evidence_key"] not in chosen]
        pages.append(dict(source_id=sid,source_pdf_page=page,source_sha256=sha,
            PDF_file=records[0]["source_pdf"],
            OCR_GEOMETRIC_PRICE_CANDIDATES=len(records),
            newly_staged_to_V9_PENDING=len(done),
            still_held_not_in_V9=len(waiting),
            all_rows_printed_source_complete_NOT_PROVEN=True,
            unit_and_project_name_require_source_visual_check=True,
            reason=";".join(sorted(set((x.get("V12_HOLD_REASONS") or "") for x in waiting)))[:700]))
    pages.sort(key=lambda p:(-p["still_held_not_in_V9"],-p["OCR_GEOMETRIC_PRICE_CANDIDATES"],p["source_id"],p["source_pdf_page"]))
    write_csv(QA/"V12-235-SOURCE-PAGES-STAGED-AND-HELD.csv",pages)
    meta=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),
        V11_machine_price_candidates=900,
        V12_staged_to_V9_Pending=606,
        V12_held_for_more_evidence=294,
        source_pages_total=len(pages),sources_total=len({r["source_id"] for r in allrows}),
        staged_pages=sum(x["newly_staged_to_V9_PENDING"]>0 for x in pages),
        held_only_pages=sum(x["newly_staged_to_V9_PENDING"]==0 for x in pages),
        hold_reason_counts_nonexclusive=dict(reasons),
        no_old_machine_db_changes=True,no_formal_price_approval=True,
        V9_source_approval_requires_RK_review=True,
        all_prices_are_unconfirmed_OCR_proposals=True)
    (QA/"V12-900-STAGED-HELD-CONTROL-SUMMARY.json").write_text(
        json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(meta,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

"""V14 primary vs independent recognition: 17 source numeric disagreements.

Retain every discrepancy and independently recorded original image crop.
Never 'repair' printed totals using multiplication or the higher confidence
OCR text alone. High-confidence disagreement receives source image review.
"""
from __future__ import annotations
import csv,json
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
OUT=QA/"v14-zero-draft-1501-geometry"
JOURNAL=OUT/"v14-1063-v6-cell-independent-readback.jsonl"
SOURCE=OUT/"v14-novel-price-triples-awaiting-second-ocr.csv"
def write_csv(path,items):
    tmp=path.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(items[0]),extrasaction="ignore")
        w.writeheader();w.writerows(items)
    tmp.replace(path)
def run():
    with SOURCE.open(encoding="utf-8-sig",newline="") as f:
        originals={r["v14_row_evidence_key"]:r for r in csv.DictReader(f)}
    rows=[json.loads(x) for x in JOURNAL.read_text("utf8").splitlines()]
    if len(rows)!=1063 or len(originals)!=1063:raise ValueError("Source provenance not complete")
    disagree=[x for x in rows if not x["all_three_independent_numeric_cells_consistent"]]
    pass_rows=[x for x in rows if x["all_three_independent_numeric_cells_consistent"]]
    if len(disagree)!=17 or len(pass_rows)!=1046:raise ValueError("1046/17 split changed")
    result=[];reasons=Counter()
    for r in disagree:
        source=originals[r["v14_row_evidence_key"]]
        problems=[role for role,state in r["independent_numeric_cell_outcomes"].items()
                  if state not in ("V5_V6_NUMERIC_EXACT_MATCH","V5_V6_NUMERIC_ROUNDING_MATCH")]
        for role in problems:
            reasons[role+":"+r["independent_numeric_cell_outcomes"][role]]+=1
        item=dict(source_id=r["source_id"],source_pdf_page=r["source_pdf_page"],
           v14_row_evidence_key=r["v14_row_evidence_key"],
           original_PDF_path=source["source_pdf_path"],
           original_PDF_sha256=r["source_sha256"],
           original_machine_source_jpg=source["original_image_path"],
           old_primary_quantity=r["first_OCR_quantity"],
           old_primary_unit_price=r["first_OCR_rate"],old_primary_amount=r["first_OCR_amount"],
           independent_v6_quantity=r["independent_OCRv6_cell_evidence"]["quantity"]["text"],
           independent_v6_unit_price=r["independent_OCRv6_cell_evidence"]["unit_price"]["text"],
           independent_v6_amount=r["independent_OCRv6_cell_evidence"]["amount"]["text"],
           v6_qty_score=r["independent_OCRv6_cell_evidence"]["quantity"]["score"],
           v6_unit_price_score=r["independent_OCRv6_cell_evidence"]["unit_price"]["score"],
           v6_amount_score=r["independent_OCRv6_cell_evidence"]["amount"]["score"],
           conflicting_fields=";".join(problems),
           original_image_qty_box=r["independent_OCRv6_cell_evidence"]["quantity"]["source_box"],
           original_image_unit_price_box=r["independent_OCRv6_cell_evidence"]["unit_price"]["source_box"],
           original_image_amount_box=r["independent_OCRv6_cell_evidence"]["amount"]["source_box"],
           v6_quantity_source_crop=r["independent_OCRv6_cell_evidence"]["quantity"]["image_crop"],
           v6_rate_source_crop=r["independent_OCRv6_cell_evidence"]["unit_price"]["image_crop"],
           v6_amount_source_crop=r["independent_OCRv6_cell_evidence"]["amount"]["image_crop"],
           risk="ORIGINAL_SOURCE_PRINTED_NUMBER_AI_OR_ENGINEER_VISUAL_RECHECK_REQUIRED",
           corrected_numeric_value_not_proposed=True,
           source_row_business_approved=False)
        result.append(item)
    result.sort(key=lambda x:(x["source_id"],int(x["source_pdf_page"]),x["v14_row_evidence_key"]))
    write_csv(OUT/"v14-17-dual-OCR-numeric-disagreements.csv",result)
    stats=dict(created_utc=datetime.now(timezone.utc).isoformat(),
       total_new_numeric_triples_from_first_OCR=1063,
       three_numeric_fields_consistent_both_engines=1046,
       disputed_or_low_confidence_numeric_lines=17,
       disputed_roles_and_reasons_nonexclusive=dict(reasons),
       independent_field_matches_not_proof_of_original_contract_stage=True,
       source_PDF_visual_human_confirmed_rows=0,
       all_17_conflicts_exported_for_source_picture_only_review=True,
       no_price_registry_publication_or_auto_repair=True)
    (OUT/"v14-1063-independent-OCR-quality-final-summary.json").write_text(
        json.dumps(stats,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(stats,ensure_ascii=False,indent=2))
if __name__=="__main__":run()

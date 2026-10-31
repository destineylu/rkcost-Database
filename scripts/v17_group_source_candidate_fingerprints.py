"""V17 isolated exact price-line fingerprint and provenance deduplication.

Matches 940 high-evidence machine hypotheses against one another and frozen
machine drafts. Identical item/name/unit/quantity/price/amount fingerprints
are RELATED not merged/approved; different source documents remain distinct
evidence with original source links. No changes to price Registry/V9/OCR.
"""
from __future__ import annotations
import csv,hashlib,json,sqlite3,unicodedata
from collections import defaultdict,Counter
from contextlib import closing
from decimal import Decimal,InvalidOperation
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
MACHINE=BASE/"machine-drafts.sqlite3"
DEST=BASE/"v16-full-source-acceptance/v16-row-candidate-triage"
INPUT=DEST/"V17-UNRESOLVED-ROW-GEOMETRY-AND-SEMANTICS.csv"
OUT=DEST/"V17-940-SOURCE-UNMATCHED-STRONG-MACHINE-PROPOSALS.csv"
GROUPS=DEST/"V17-EXACT-PRICE-FINGERPRINT-PROVENANCE-GROUPS.csv"
REPEATED=DEST/"V17-REPEATED-PRICE-FINGERPRINT-PROVENANCE-GROUPS.csv"
ALL=DEST/"V17-1625-REVIEW-DISPOSITION.csv"
SUMMARY=DEST/"V17-FINGERPRINT-PROVENANCE-SUMMARY.json"

def normalize_name(x):
    return "".join(c.lower() for c in unicodedata.normalize("NFKC",str(x or "")) if c.isalnum())
def normalize_unit(x):
    return unicodedata.normalize("NFKC",str(x or "")).lower().replace("㎡","m2").replace("²","2").replace("³","3").replace(" ","")
def number(x):
    try:
        d=Decimal(str(x or "").replace(",","").strip())
        return str(d.normalize()) if d.is_finite() else None
    except (InvalidOperation,ValueError):return None
def key(name,unit,quantity,unit_price,amount):
    vals=[normalize_name(name),normalize_unit(unit),number(quantity),
          number(unit_price),number(amount)]
    if not vals[0] or not vals[1] or any(v is None for v in vals[2:]):return None
    return tuple(vals)
def id_for(k):return hashlib.sha256(json.dumps(k,ensure_ascii=False,separators=(",",":")).encode("utf8")).hexdigest()[:24]
def ro(path):return sqlite3.connect("file:"+path.resolve().as_posix()+"?mode=ro",uri=True)
def write(path,records):
    if not records:return
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(records[0].keys()))
        w.writeheader();w.writerows(records)

def main():
    with INPUT.open("r",encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
    matching=defaultdict(set)
    with closing(ro(MACHINE)) as db:
        for sid,page,name,unit,q,p,a in db.execute("""
            SELECT source_id,page_number,item_name,unit,quantity,unit_price,amount
            FROM machine_row_drafts"""):
            k=key(name,unit,q,p,a)
            if k:matching[k].add((sid,int(page)))
    strong=[]
    others=[]
    for r in rows:
        eligible=(
            r["context_bind_status"]=="NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED"
            and r["name_hint_cross_evidence"]=="NAME_HINT_INDEPENDENTLY_CONSISTENT"
            and r["independent_gpu_numeric_status"]=="DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT"
            and int(r["machine_drafts"])==0
            and r["original_candidate_category"]=="NO_EXISTING_ROW_MATCH_POSSIBLE_NEW_LINE"
            and r["possible_multiple_price_columns"]=="False")
        if eligible:strong.append(dict(r))
        else:others.append(dict(r))
    bykey=defaultdict(list)
    for row in strong:
        k=key(row["item_name_proposal"],row["unit_proposal"],row["quantity"],
              row["unit_price"],row["printed_amount"])
        if not k:raise ValueError("Candidate numeric fingerprint missing")
        bykey[k].append(row)
    group_rows=[]
    for k,members in bykey.items():
        group_id=id_for(k)
        representative=members[0]
        sids=sorted(set(x["source_id"] for x in members))
        locations=sorted(set((x["source_id"],int(x["page"])) for x in members))
        prior=sorted(matching.get(k,set()))
        elsewhere=sorted(set(prior)-set(locations))
        provenance=[dict(source_id=x["source_id"],page=int(x["page"]),
                   candidate_id=x["candidate_id"],source_pdf_path=x["source_pdf_path"],
                   source_raster_path=x["source_raster_path"]) for x in members]
        status=(
            "SAME_EXACT_VALUE_REPEATED_ACROSS_SOURCE_FILES_OR_PAGES" if len(members)>1 else
            "EXACT_VALUES_MATCH_EXISTING_MACHINE_DRAFT_OTHER_LOCATION" if elsewhere else
            "NO_EXACT_VALUE_DUPLICATE_FOUND_IN_SCREENED_DATA")
        group_rows.append(dict(
            fingerprint=group_id,representative_name=representative["item_name_proposal"],
            normalized_name=k[0],unit=representative["unit_proposal"],
            normalized_unit=k[1],quantity=k[2],unit_price=k[3],amount=k[4],
            status=status,candidate_occurrences=len(members),
            unique_source_PDFs=len(sids),distinct_source_pages=len(locations),
            matching_original_machine_locations=len(prior),
            matching_machine_elsewhere_count=len(elsewhere),
            source_ids=";".join(sids),
            candidate_source_pages=";".join(x+":"+str(y) for x,y in locations),
            original_machine_draft_source_pages=";".join(x+":"+str(y) for x,y in prior),
            original_machine_draft_elsewhere=";".join(x+":"+str(y) for x,y in elsewhere),
            evidence_json=json.dumps(provenance,ensure_ascii=False),
            cannot_assume_same_project_or_version=True,
            cannot_count_distinct_source_price_observations_from_fingerprint_only=True,
            source_visual_verified=False,source_price_stage_verified=False,
            official_price_approved=False))
        for m in members:
            m["exact_price_fingerprint"]=group_id
            m["repeated_candidate_occurrences"]=len(members)
            m["matching_original_machine_locations"]=len(prior)
            m["matching_machine_elsewhere_count"]=len(elsewhere)
            m["cross_pdf_duplicate_hypothesis"]=len(sids)>1
            m["same_pdf_multiple_pages_hypothesis"]=len(locations)>len(sids)
            m["repeated_in_candidate_screen"]=len(members)>1
            m["not_a_unique_approved_price_observation"]=True
            m["candidate_queue_status"]="STRONG_MACHINE_ONLY_NOT_SOURCE_APPROVED"
    for r in others:r["candidate_queue_status"]="REQUIRES_FURTHER_CONTEXT_OR_CROSS_COLUMN_REVIEW"
    group_rows.sort(key=lambda x:(-int(x["candidate_occurrences"]),
                                  -int(x["matching_machine_elsewhere_count"]),
                                  -abs(Decimal(x["amount"])),x["fingerprint"]))
    strong.sort(key=lambda x:(-abs(Decimal(str(x["printed_amount"]).replace(",",""))),
                              x["source_id"],int(x["page"])))
    write(OUT,strong);write(GROUPS,group_rows)
    write(REPEATED,[x for x in group_rows if int(x["candidate_occurrences"])>1 or
                   int(x["matching_machine_elsewhere_count"])>0])
    # Full 1,625 disposition report; no candidate deleted, approvals always false.
    merged=[]
    for r in strong:
        merged.append(dict(candidate_id=r["candidate_id"],source_id=r["source_id"],
            page=r["page"],item_name_proposal=r["item_name_proposal"],
            unit_proposal=r["unit_proposal"],quantity=r["quantity"],
            unit_price=r["unit_price"],printed_amount=r["printed_amount"],
            source_pdf_path=r["source_pdf_path"],source_raster_path=r["source_raster_path"],
            disposition=r["candidate_queue_status"],price_fingerprint=r["exact_price_fingerprint"],
            fingerprint_occurrences=r["repeated_candidate_occurrences"],
            matches_machine_elsewhere=r["matching_machine_elsewhere_count"],
            source_truth_verified=False,approved_price=False))
    for r in others:
        merged.append(dict(candidate_id=r["candidate_id"],source_id=r["source_id"],
            page=r["page"],item_name_proposal=r["item_name_proposal"],
            unit_proposal=r["unit_proposal"],quantity=r["quantity"],
            unit_price=r["unit_price"],printed_amount=r["printed_amount"],
            source_pdf_path=r["source_pdf_path"],source_raster_path=r["source_raster_path"],
            disposition=r["candidate_queue_status"],price_fingerprint="",
            fingerprint_occurrences="",matches_machine_elsewhere="",
            source_truth_verified=False,approved_price=False))
    write(ALL,merged)
    repeats=[x for x in group_rows if int(x["candidate_occurrences"])>1]
    summary=dict(schema="V17_EXACT_SOURCE_PRICE_FINGERPRINTS_MACHINE_ONLY_01",
        unresolved_candidates=len(rows),
        stronger_machine_only_candidate_rows=len(strong),
        stronger_candidates_with_distinct_value_fingerprints=len(bykey),
        stronger_candidates_repeated_in_other_screen_pages=sum(r["repeated_in_candidate_screen"] for r in strong),
        repeated_exact_fingerprint_groups=len(repeats),
        rows_in_repeated_fingerprint_groups=sum(int(x["candidate_occurrences"]) for x in repeats),
        stronger_candidates_matching_original_machine_drafts_elsewhere=sum(r["matching_machine_elsewhere_count"]>0 for r in strong),
        still_other_rows_needing_context_review=len(others),
        source_documents_are_never_automatically_deduplicated=True,
        exact_same_name_price_not_equivalent_to_same_contract_or_provenance=True,
        source_truth_verified_rows=0,formal_price_publications=0,
        outputs=dict(strong_candidate_rows=str(OUT),fingerprint_groups=str(GROUPS),
                     repeated_groups=str(REPEATED),all_dispositions=str(ALL)))
    SUMMARY.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":main()

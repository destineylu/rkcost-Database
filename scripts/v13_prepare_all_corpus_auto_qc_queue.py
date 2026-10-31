"""V13 full-corpus QA work queue and sample: aggregated, automation-first.

All 14,265 source pages were already evaluated in independent V13 risk
census. This step *plans* second-OCR ROI/page-type checks for P0/P1, plus
a 64-page stratified blind source audit sample; no pretend approvals.
"""
from __future__ import annotations
import csv,json,hashlib,random
from pathlib import Path
from collections import defaultdict,Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
INPUT=QA/"V13-FULL-14265-SOURCE-PAGE-QC-RISK-REGISTER.csv"
def write_csv(p,rows):
    if not rows:raise ValueError("Empty quality control queue")
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        wr=csv.DictWriter(f,fieldnames=list(rows[0]),extrasaction="ignore")
        wr.writeheader();wr.writerows(rows)
    tmp.replace(p)
def prepare():
    with INPUT.open("r",encoding="utf-8-sig",newline="") as f:pages=list(csv.DictReader(f))
    if len(pages)!=14265 or len({x["page_key"] for x in pages})!=14265:
        raise ValueError("Full-corpus QA census changed")
    high=[x for x in pages if x["risk_tier"] in ("P0","P1")]
    if len(high)!=1986:raise ValueError("Expected 1,986 high-risk source pages")
    tasks=[];reasons=Counter()
    for row in high:
        n=int(row["original_machine_rows"])
        held=int(row["V12_held_not_staged"])
        if row["status"]=="ERROR":
            task="RETRIED13_ORIGINAL_PDF_VISUAL_PAGE_TYPE_VERIFY"
        elif held:
            task="V13_DUAL_OCR_RECONCILIATION_STILL_HELD_OR_NEWLY_STAGED"
        elif n==0:
            task="PP_OCRV6_SOURCE_IMAGE_PRICE_TABLE_CELL_PROPOSAL_AND_PAGE_ROW_COUNT"
        elif int(row["amount_exception_machine_rows"])>0:
            task="AMOUNT_COLUMN_AND_FREQUENCY_ADDITIONAL_FEE_SOURCE_BINDING"
        else:
            task="OCR_CODE_NAME_UNIT_QTY_RATE_AMOUNT_AND_PAGE_ROW_CENSUS"
        reasons[task]+=1
        r=dict(source_id=row["source_id"],source_sha=row["source_sha"],page=row["page"],
          page_key=row["page_key"],source_file=row["source_file"],risk_tier=row["risk_tier"],
          risk_reason=row["risk_reason"],recommended_automated_check=task,
          original_machine_rows=n,known_v12_OCR_held=held,
          known_arithmetic_exception_rows=row["amount_exception_machine_rows"],
          existing_OCR_tokens=row["OCR_recognized_tokens"],
          independently_approved_price=0,
          status="AUTOMATION_QUEUED_NOT_FINISHED_SOURCE_VISUAL",
          rejection_requires_row_screenshot_and_independent_evidence=True,
          no_mass_human_row_confirmation=True)
        tasks.append(r)
    priority=lambda r:(r["risk_tier"],-int(r["known_v12_OCR_held"]),
               -int(r["known_arithmetic_exception_rows"]),
               -int(r["original_machine_rows"]==0),r["source_id"],int(r["page"]))
    tasks.sort(key=priority)
    write_csv(QA/"V13-P0-P1-1986-AUTOMATED-IMAGE-QA-WORKQUEUE.csv",tasks)
    grouped=defaultdict(list)
    for t in tasks:grouped[(t["source_id"],t["source_sha"],t["source_file"])].append(t)
    sources=[]
    for (sid,sha,file),case in grouped.items():
        sources.append(dict(source_id=sid,source_sha=sha,source_file=file,
            P0_source_pages=sum(x["risk_tier"]=="P0" for x in case),
            P1_source_pages=sum(x["risk_tier"]=="P1" for x in case),
            total_P0_P1_source_pages=len(case),
            pages=";".join(x["page"] for x in case),
            manual_workflow="ONE_SOURCE_PDF_VERSION_AND_CONTRACT_PROVENANCE_CHECK_ONLY_WHEN_MACHINE_HAS_UNRESOLVED_CONFLICT",
            arbitrary_price_changes_prohibited=True))
    sources.sort(key=lambda r:(-r["P0_source_pages"],-r["P1_source_pages"],r["source_id"]))
    write_csv(QA/"V13-P0-P1-HIGH-RISK-PDFS-AGGREGATED.csv",sources)
    # Separate stratified random quality sample: the source-page population
    # stratification and design weight N_h/n_h are retained. This is for an
    # independent blinded image/source-truth audit, not the targeted top-48.
    blind=[]
    for tier in ("P0","P1","P2","P3"):
        original=[x for x in pages if x["risk_tier"]==tier]
        N=len(original);sample_count=16
        seed=int(hashlib.sha256(("V13_BLIND_CORPUS_SOURCE_PAGE_20261019_"+tier).encode()).hexdigest()[:15],16)
        chosen=random.Random(seed).sample(original,sample_count)
        for p in chosen:
            blind.append(dict(source_id=p["source_id"],source_sha=p["source_sha"],
              page=int(p["page"]),risk_tier=tier,risk_reason=p["risk_reason"],
              source_file=p["source_file"],source_page_population_in_this_stratum=N,
              sampled_pages_in_this_stratum=sample_count,
              population_weight_per_sampled_page=round(N/sample_count,7),
              independent_visual_source_ground_truth_done=False,
              actual_printed_price_detail_count="",
              extracted_machine_recall_matched_count="",
              exact_source_quantity_unit_rate_amount_field_check="",
              human_expert_last_resort_only=True,
              reviewer_approval_status="NOT_REVIEWED",
              source_pdf_sampling_is_cluster_sensitive=True))
    blind.sort(key=lambda x:(x["risk_tier"],x["source_id"],x["page"]))
    write_csv(QA/"V13-64-STRATIFIED-SOURCE-PAGE-BLIND-QA-PILOT.csv",blind)
    summary=dict(created_utc=datetime.now(timezone.utc).isoformat(),
         total_source_pages=14265,all_source_pages_machine_risk_triaged=True,
         P0_P1_automated_priority_source_pages=len(high),
         P0_P1_source_documents=len(sources),
         work_by_automation_type=dict(reasons),
         source_page_sample_proposed_by_stratum=16,
         blind_sample_64_not_yet_source_verified=True,
         blind_sample_source_truth_correctness_or_recall_estimate=None,
         source_document_duplicates_in_sample_may_require_cluster_correction=True,
         exact_accuracy_target_99_percent_requires_separate_inference_and_sufficient_power=True,
         first_manual_engineer_work_is_only_unresolved_decisions_after_AI_or_OCR_compares=True,
         not_unattended_ChatGPT_image_review_without_independent_vision_service=True,
         original_machine_and_review_and_price_dbs_never_modified=True)
    (QA/"V13-ALL-SOURCE-QC-AUTOMATION-WORKPLAN-SUMMARY.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":prepare()

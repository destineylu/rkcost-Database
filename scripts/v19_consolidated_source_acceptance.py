"""V19 unified 1,349-PDF acceptance gap inventory; no price approvals or OCR."""
from __future__ import annotations
import csv,json,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
OUT=BASE/'v19-consolidated-acceptance';OUT.mkdir(parents=True,exist_ok=True)
def csvrows(path):
 with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def main():
 sources=csvrows(BASE/'V16-1349-PDF-ACCEPTANCE-AND-UNRESOLVED-REGISTER.csv')
 machine=csvrows(BASE/'v18-original-machine-row-gate/V18-9976-MACHINE-ROW-QUALITY-REGISTER.csv')
 token=csvrows(BASE/'v19-existing-machine-row-token-audit/V19-9976-MACHINE-ROW-TOKEN-EVIDENCE.csv')
 candidates=csvrows(BASE/'v18-source-pdf-reconciliation/V18-2104-SOURCE-PDF-AND-MACHINE-CROSSCHECK.csv')
 gpu=csvrows(BASE/'v18-gpu-local-field-recheck/V18-GPU-317-SEMANTIC-FIELD-MERGE.csv')
 assert len(sources)==1349 and len(machine)==9976 and len(token)==9976 and len(candidates)==2104 and len(gpu)==317
 machine_by=collections.defaultdict(collections.Counter)
 for r in machine:machine_by[r['source_sha256']][r['machine_status']]+=1
 machine_states={x['draft_id']:x['machine_status'] for x in machine}
 tok_by=collections.defaultdict(collections.Counter)
 for r in token:
  if r['status']=='OCR_ROLE_GEOMETRY_CORROBORATES_MACHINE_FIELDS_NOT_SOURCE_TRUTH' and machine_states[r['draft_id']]=='MACHINE_DETAIL_REPAIR_REQUIRED':
   tok_by[r['source_sha256']]['OCR_STANDARD_ROLE_MATCH']+=1
 cand_by=collections.defaultdict(collections.Counter)
 for r in candidates:cand_by[r['source_sha256']][r['disposition']]+=1
 # This measures evidence readiness only; not source truth or complete recall.
 documents=[]
 for s in sources:
  sha=s['sha'];mc=machine_by[sha];tc=tok_by[sha];cc=cand_by[sha]
  page=int(s['page_count'] or 0);errors=int(s['machine_error_pages'] or 0);rows=int(s['machine_rows'] or 0)
  candidate_total=sum(cc.values())
  existing_primary=mc['MACHINE_FIELDS_COMPLETE_SOURCE_TRUTH_PENDING']+tc['OCR_STANDARD_ROLE_MATCH']
  pending_standard=max(0,mc['MACHINE_DETAIL_REPAIR_REQUIRED']-tc['OCR_STANDARD_ROLE_MATCH'])
  special=mc['SPECIAL_PRICING_STRUCTURE_ISOLATED_REQUIRES_DEDICATED_PARSER']
  stage_candidates=cc['MACHINE_STAGED_REQUIRES_CONTRACT_AND_ROW_TRUTH']+cc['MACHINE_FIELD_REPAIR_PROPOSAL_NEEDS_SOURCE_TRUTH']
  needs_field=cc['FIELD_EVIDENCE_INCOMPLETE']
  questionable=cc['NUMERIC_OCR_OR_ARITHMETIC_CONFLICT']
  alt=cc['QUARANTINED_ALTERNATE_OR_DUPLICATE_HYPOTHESIS_NOT_DROPPED']
  issues=[]
  if page==0:issues.append('PDF_ZERO_PAGES')
  if errors:issues.append('FIRST_OCR_ERROR_PAGES')
  if pending_standard:issues.append('ORIGINAL_STANDARD_ROW_FIELD_REPAIR')
  if special:issues.append('SPECIAL_PRICE_SCHEMA')
  if needs_field:issues.append('NEW_CANDIDATE_FIELD_REPAIR')
  if questionable:issues.append('NUMERIC_CONFLICT')
  if alt:issues.append('ALT_PRICE_OR_DUPLICATE_COLUMNS')
  if int(s['known_machine_risk_pages'] or 0):issues.append('SOURCE_PAGE_RECALL_NOT_PROVEN')
  documents.append(dict(source_id=s['source_id'],sha=sha,source_file=s['source_file'],
    pages=page,machine_rows=rows,machine_error_pages=errors,
    independent_screen_pages=s['independently_checked_pages'],
    machine_detail_field_ready_not_approved=existing_primary,
    machine_standard_detail_repair_remaining=pending_standard,
    special_pricing_structures=special,
    new_numeric_candidate_rows=candidate_total,
    new_candidate_machine_staging_or_repair_proposal=stage_candidates,
    new_candidate_field_repair_remaining=needs_field,
    numeric_conflict_rows=questionable,
    alternate_or_duplicate_column_hypotheses=alt,
    machine_risk_pages=s['known_machine_risk_pages'],
    unresolved_flags=';'.join(issues),
    source_price_line_recall_verified=False,
    formal_business_approved_rows=0,
    formal_publication_allowed=False))
 documents.sort(key=lambda r:(not bool(r['machine_error_pages']),-(r['machine_standard_detail_repair_remaining']+r['new_candidate_field_repair_remaining']+r['numeric_conflict_rows']),r['source_id']))
 with (OUT/'V19-1349-PDF-CONDITION-AND-ACCEPTANCE-QUEUE.csv').open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(documents[0]));writer.writeheader();writer.writerows(documents)
 stats=dict(utc=datetime.now(timezone.utc).isoformat(),source_PDFs=len(documents),
   total_pages=sum(int(r['pages']) for r in documents),machine_rows=sum(int(r['machine_rows']) for r in documents),
   machine_error_pages=sum(int(r['machine_error_pages']) for r in documents),
   source_files_with_original_ocr_errors=sum(bool(int(r['machine_error_pages'])) for r in documents),
   zero_page_sources=sum(int(r['pages'])==0 for r in documents),
   machine_role_or_fields_evidence_rows=sum(r['machine_detail_field_ready_not_approved'] for r in documents),
   machine_standard_repair_remaining=sum(r['machine_standard_detail_repair_remaining'] for r in documents),
   specialist_price_structures=sum(r['special_pricing_structures'] for r in documents),
   new_numeric_candidate_rows=sum(r['new_numeric_candidate_rows'] for r in documents),
   all_sources_business_price_truth_confirmed=0,formal_approval_count=0,
   source_recall_complete=False,all_fields_independently_accepted=False)
 (OUT/'V19-CONSOLIDATED-ACCEPTANCE-SUMMARY.json').write_text(json.dumps(stats,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(stats,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

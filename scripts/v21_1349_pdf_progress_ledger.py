"""V21 consolidate 1349 PDFs into machine evidence/action ledger after targeted checks."""
import csv,json,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
B=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
OUT=B/'v21-source-by-source-progress';OUT.mkdir(parents=True,exist_ok=True)
def rows(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def run():
 docs=rows(B/'v19-consolidated-acceptance/V19-1349-PDF-CONDITION-AND-ACCEPTANCE-QUEUE.csv')
 native=rows(B/'v21-native-price-cell-reconciliation/V21-514-NATIVE-SOURCE-CELL-CHECK.csv')
 gpu=rows(B/'v21-ocr-exception-gpu-rowstrips/V21-323-GPU-NUMERIC-CROSSCHECK.csv')
 comp=rows(B/'v21-comparative-column-groups/V21-COMPARATIVE-ROW-AND-COLUMN-REGISTER.csv')
 typed=rows(B/'v20-special-price-structure-gates/V20-4532-SPECIAL-PRICE-TYPED-QUEUE.csv')
 assert (len(docs),len(native),len(gpu),len(typed))==(1349,514,323,4532)
 by_native=collections.defaultdict(collections.Counter)
 by_gpu=collections.defaultdict(collections.Counter)
 by_comp=collections.defaultdict(collections.Counter)
 by_typed=collections.defaultdict(collections.Counter)
 for x in native:by_native[x['source_id']][x['classification']]+=1
 for x in gpu:by_gpu[x['source_id']][x['state']]+=1
 for x in comp:by_comp[x['source_id']][x['column_semantic_state']]+=1
 for x in typed:by_typed[x['source_id']][x['family']]+=1
 data=[];stats=collections.Counter()
 for doc in docs:
  sid=doc['source_id'];nv=by_native[sid];gp=by_gpu[sid];cmp=by_comp[sid];typ=by_typed[sid]
  pending=int(doc['machine_standard_detail_repair_remaining'])
  # A hypothesis or a successful source image crop does not remove a business truth blocker.
  urgent=(int(doc['machine_error_pages'] or 0)>0 or int(doc['pages'])==0)
  if urgent:nextaction='REPAIR_SOURCE_DOCUMENT_OR_ERROR_PAGE'
  elif cmp['MULTIPLE_DISTINCT_QUOTES_NO_WINNER_SELECTED']:nextaction='BIND_VENDOR_QUOTE_COLUMNS_AND_AWARD'
  elif pending or int(doc['new_candidate_field_repair_remaining']):nextaction='FOCUSED_ROW_FIELD_TRUTH_REVIEW'
  elif int(doc['machine_risk_pages'] or 0):nextaction='SOURCE_ROW_RECALL_AND_PAGE_TOTAL_ACCEPTANCE'
  else:nextaction='SOURCE_ROW_RECALL_AND_DOCUMENT_SCOPE_ACCEPTANCE'
  stats[nextaction]+=1
  data.append(dict(**doc,
   v21_native_source_exception_count=sum(nv.values()),
   v21_native_numeric_hypotheses=nv['SINGLE_NUMBER_WITH_ARITHMETIC_CORROBORATION_NOT_SOURCE_TRUTH'],
   v21_targeted_gpu_ocr_rows=sum(gp.values()),
   v21_ocr_existing_numbers_seen=gp['EXISTING_NUMERIC_VALUES_VISIBLE_IN_ROW_STRIP_NOT_SOURCE_TRUTH'],
   v21_gpu_numeric_hypotheses=gp['GPU_ARITHMETIC_SUPPORTED_CORRECTION_HYPOTHESIS_NOT_SOURCE_TRUTH'],
   v21_compared_line_groups=sum(cmp.values()),
   v21_compared_multi_price_line_groups=cmp['MULTIPLE_DISTINCT_QUOTES_NO_WINNER_SELECTED'],
   v21_special_pricing_categories=json.dumps(dict(typ),ensure_ascii=False),
   next_primary_action=nextaction,
   checkpoint_price_business_truth='NOT_VERIFIED',
   authorization_required=True))
 with (OUT/'V21-1349-PDF-EVIDENCE-AND-NEXT-ACTION.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
 result=dict(utc=datetime.now(timezone.utc).isoformat(),source_PDFs=len(data),
  next_primary_action_counts=dict(stats),native_exception_evidence=sum(int(x['v21_native_source_exception_count']) for x in data),
  focused_gpu_ocr_evidence=sum(int(x['v21_targeted_gpu_ocr_rows']) for x in data),
  cross_quote_row_groups=sum(int(x['v21_compared_line_groups']) for x in data),
  distinct_multi_price_groups=sum(int(x['v21_compared_multi_price_line_groups']) for x in data),
  source_business_truth_confirmed=0,officially_approved=0,official_price_registry_mutated=False)
 (OUT/'V21-1349-SOURCE-PROGRESS-SUMMARY.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':run()

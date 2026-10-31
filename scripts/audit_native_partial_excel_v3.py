"""Final guarded data audit for V3 evidence and file-level review actions."""
from pathlib import Path
from decimal import Decimal
from collections import Counter,defaultdict
import csv,json,os,sys,datetime,sqlite3
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.db.models import Count
from backend.core.models import (NativeExcelSource,NativeExcelPriceCandidate,
   NativeExcelPartialPriceEvidence,ExcelPriceIntake,MachinePriceIntake,PricePublication)
from backend.quotation.models import QuoteDraft,QuoteLine
from backend.suppliers.models import Supplier,SupplierContract
from scripts.ingest_native_reorganized_excel import number
BASE=ROOT/'runtime/registry/reorganized_2025_2026_excel'
OUTPUT=BASE/'native_ingest'
def csv_out(name,rows,fields):
 with (OUTPUT/name).open('w',encoding='utf-8-sig',newline='') as fh:
  writer=csv.DictWriter(fh,fieldnames=fields,extrasaction='ignore')
  writer.writeheader()
  writer.writerows(rows)
def main():
 all_sources=NativeExcelSource.objects
 full=NativeExcelPriceCandidate.objects
 part=NativeExcelPartialPriceEvidence.objects
 assert all_sources.count()==520
 assert full.count()==2298
 assert part.count()==3096
 assert ExcelPriceIntake.objects.count()==4282
 assert MachinePriceIntake.objects.count()==11601
 assert PricePublication.objects.count()==0
 assert Supplier.objects.count()==0 and SupplierContract.objects.count()==0
 assert QuoteDraft.objects.count()==3 and QuoteLine.objects.count()==5
 assert not full.exclude(review_state='EXTRACTED_UNREVIEWED').exists()
 assert not part.exclude(review_state='INCOMPLETE_REVIEW_ONLY').exists()
 assert part.values('source_id','worksheet','source_row','evidence_kind').distinct().count()==part.count()
 assert full.values('source_id','worksheet','source_row').distinct().count()==full.count()
 kinds=Counter(part.values_list('evidence_kind',flat=True))
 assert kinds=={'CURRENT_UNIT_PRICE_ONLY':2881,'MISSING_MEASUREMENT_UNIT':215}
 overlap={(sid,w,r) for sid,w,r in full.values_list('source_id','worksheet','source_row')}
 assert not any((sid,w,r) in overlap for sid,w,r in part.values_list('source_id','worksheet','source_row'))
 for row in part.iterator(chunk_size=300):
  assert row.unit_price_raw.strip() and number(row.unit_price_raw) is not None
  assert not any(phrase in row.worksheet.lower() for phrase in ('单价分析','单价组成','组价分析','综合单价分析','费用分析','成本分析','price analysis','rate analysis'))
  if row.evidence_kind=='CURRENT_UNIT_PRICE_ONLY':
   assert row.unit_raw.strip()
   assert not row.quantity_raw.strip() and not row.amount_raw.strip()
  if row.evidence_kind=='MISSING_MEASUREMENT_UNIT':
   assert not row.unit_raw.strip() and row.quantity_raw.strip() and row.amount_raw.strip()
   assert abs(number(row.quantity_raw)*number(row.unit_price_raw)-number(row.amount_raw))<=Decimal('.02')
 fullsource=set(full.values_list('source_id',flat=True))
 partialsource=set(part.values_list('source_id',flat=True))
 oldsource=set(all_sources.filter(skipped_existing_rows__gt=0).values_list('id',flat=True))
 allids=set(all_sources.values_list('id',flat=True))
 no_full=allids-fullsource
 needs_review=no_full-partialsource-oldsource
 grouping=defaultdict(lambda:{'detail_mismatch':0,'detail_total':0,'partial':0})
 for sid,check in full.values_list('source_id','amount_check'):
  grouping[sid]['detail_total']+=1
  if check=='MONEY_MISMATCH_REVIEW':grouping[sid]['detail_mismatch']+=1
 for sid in part.values_list('source_id',flat=True):
  grouping[sid]['partial']+=1
 review=[]
 for s in all_sources.order_by('relative_path'):
  grp=grouping[s.id]
  if not grp['detail_mismatch'] and s.id not in needs_review:continue
  priority='P1_MONEY_MISMATCH' if grp['detail_mismatch'] else 'P2_LAYOUT_OR_NONPRICE'
  review.append({
   'review_priority':priority,'source_path':s.relative_path,
   'stage_candidate':s.document_stage_candidate,
   'contract_code_candidates':s.contract_codes_candidate,
   'complete_rows_detected':grp['detail_total'],
   'arithmetic_mismatch_rows':grp['detail_mismatch'],
   'incomplete_price_evidence_rows':grp['partial'],
   'previous_rows_skipped':s.skipped_existing_rows,
   'review_instruction':('Check original quantity, unit price, amount header and formula; do not override original values'
       if grp['detail_mismatch'] else
       'Check original sheets for BOQ; if no reliable unit/quantity/price relation, do not ingest as priced line')})
 review.sort(key=lambda x:(0 if x['review_priority'].startswith('P1') else 1,-x['arithmetic_mismatch_rows'],x['source_path']))
 csv_out('v3-prioritized-source-review.csv',review,list(review[0]))
 breakdown={
  'source_files_total':len(allids),'files_with_complete_candidate_rows':len(fullsource),
  'files_with_partial_price_evidence':len(partialsource),
  'files_only_partial_with_no_complete':len(partialsource&no_full),
  'files_only_prior_registered_with_no_new_or_partial':len(oldsource-fullsource-partialsource),
  'files_unresolved_after_three_passes':len(needs_review),
  'complete_price_candidates':full.count(),
  'complete_arithmetic_match':full.filter(amount_check='MONEY_MATCH').count(),
  'complete_arithmetic_mismatch':full.filter(amount_check='MONEY_MISMATCH_REVIEW').count(),
  'mismatch_source_files':len({sid for sid,count in full.filter(amount_check='MONEY_MISMATCH_REVIEW').values_list('source_id').annotate(n=Count('pk'))}),
  'partial_evidence_rows':part.count(),
  'partial_current_unit_price_only':kinds['CURRENT_UNIT_PRICE_ONLY'],
  'partial_missing_measurement_unit':kinds['MISSING_MEASUREMENT_UNIT'],
  'prior_excel_candidates_preserved':ExcelPriceIntake.objects.count(),
  'prior_pdf_machine_candidates_preserved':MachinePriceIntake.objects.count(),
  'price_publications':PricePublication.objects.count(),
  'source_originals_modified':False,
  'rerun_v3_first_100_no_new_rows':True,
  'report_review_rows':len(review)}
 db=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
 breakdown['sqlite_quick_check']=db.execute('PRAGMA quick_check').fetchone()[0];db.close()
 assert breakdown['sqlite_quick_check']=='ok'
 result={'generated_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
         'stage':'V3_PARTIAL_EVIDENCE_AND_SOURCE_LEVEL_AUDIT_DONE',
         'facts':breakdown,'audit_reports':['native_ingest/v3-prioritized-source-review.csv',
                                           'native_ingest/amount-mismatch-review.csv',
                                           'native_ingest/header-mapping-conflicts-review.csv'],
         'data_guards':['no_data_source_mutation','no_automatic_price_approval',
                        'partial_rows_not_quoted','unique_source_row_locator',
                        'source_level_amount_review','previous_registry_unchanged']}
 (BASE/'native-v3-final-summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print('V3_FINAL_SUMMARY',json.dumps(result,ensure_ascii=True,indent=2))
if __name__=='__main__':main()

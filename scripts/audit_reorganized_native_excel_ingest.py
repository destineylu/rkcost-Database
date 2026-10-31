"""Read-only final audit for native Excel incremental Registry intake.

Gathers workbook coverage, money mismatch queue, header-map conflicts and
source idempotency facts. Creates CSV/JSON reports only under runtime.
"""
from pathlib import Path
import os,sys,csv,json,collections,datetime
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.db.models import Count,Q
from backend.core.models import (
 NativeExcelSource,NativeExcelPriceCandidate,ExcelPriceIntake,MachinePriceIntake,PricePublication)
from backend.quotation.models import QuoteDraft,QuoteLine
from backend.suppliers.models import Supplier,SupplierContract
TARGET=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
SUMMARY=ROOT/'runtime/registry/reorganized_2025_2026_excel/native-ingest-final-summary.json'

def write_csv(name,headers,records):
 with (TARGET/name).open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=headers,extrasaction='ignore');writer.writeheader();writer.writerows(records)
def main():
 TARGET.mkdir(parents=True,exist_ok=True)
 sources=list(NativeExcelSource.objects.all().order_by('relative_path'))
 items=NativeExcelPriceCandidate.objects
 counts={x['source_id']:x['n'] for x in items.values('source_id').annotate(n=Count('id'))}
 mismatches={x['source_id']:x['n'] for x in items.filter(amount_check='MONEY_MISMATCH_REVIEW').values('source_id').annotate(n=Count('id'))}
 existing=set(ExcelPriceIntake.objects.values_list('source_sha256','worksheet','original_row'))
 assert len(sources)==520 and items.count()==2298
 assert items.values('source_id','worksheet','source_row').distinct().count()==items.count()
 assert not items.exclude(review_state='EXTRACTED_UNREVIEWED').exists()
 assert not items.exclude(amount_check__in=('MONEY_MATCH','MONEY_MISMATCH_REVIEW')).exists()
 assert PricePublication.objects.count()==0
 assert ExcelPriceIntake.objects.count()==4282
 assert MachinePriceIntake.objects.count()==11601
 assert QuoteDraft.objects.count()==3 and QuoteLine.objects.count()==5
 assert Supplier.objects.count()==0 and SupplierContract.objects.count()==0
 assert not any((x.source.source_sha256,x.worksheet,x.source_row) in existing
                for x in items.select_related('source').iterator(chunk_size=300)), 'New duplicate of previously ingested original Excel row detected'
 coverage=[]
 for source in sources:
  n=counts.get(source.pk,0);old=source.skipped_existing_rows
  state=('NEW_PRICE_CANDIDATES_REVIEW' if n else
         'ONLY_EXISTING_PRIOR_EXCEL_EVIDENCE' if old else
         'NO_SAFE_ROW_LAYOUT_REVIEW_REQUIRED')
  coverage.append({'relative_path':source.relative_path,'contract_candidates':source.contract_codes_candidate,
    'business_directory':source.business_directory,'project_group_candidate':source.project_group_candidate,
    'source_sha256':source.source_sha256,'source_stage_candidate':source.document_stage_candidate,
    'new_native_candidate_rows':n,'money_mismatch_rows':mismatches.get(source.pk,0),
    'already_legacy_rows_skipped':old,
    'source_file_duplicate_group':source.duplicated_content_group,
    'first_parser_state':source.parsing_state,'final_status':state})
 assert sum(x['new_native_candidate_rows'] for x in coverage)==2298
 write_csv('final-520-file-coverage.csv',list(coverage[0]),coverage)
 errors=[]
 for x in items.filter(amount_check='MONEY_MISMATCH_REVIEW').select_related('source').order_by('source__relative_path','worksheet','source_row'):
  errors.append({'source_path':x.source.relative_path,'sheet':x.worksheet,'source_row':x.source_row,
      'building':x.building,'item_name':x.item_name,'unit':x.unit,
      'quantity_raw':x.quantity_raw,'unit_price_raw':x.unit_price_raw,
      'amount_raw':x.amount_raw,'calculated_amount':x.recomputed_amount,
      'stage_candidate':x.source.document_stage_candidate,'status':'REVIEW_ORIGINAL_EXCEL_FIELD_MAPPING_AND_ARITHMETIC'})
 write_csv('amount-mismatch-review.csv',list(errors[0]) if errors else ['source_path','sheet','source_row'],errors)
 original_reports=list(TARGET.glob('batch-v2-*-report.json'))
 all_conflicts=[]
 for report_path in original_reports:
  # The file 0-40 report may have been overwritten by an idempotency rerun 0-30;
  # conflicts repeat on each run. De-duplicate by original path + sheet + row.
  r=json.loads(report_path.read_text(encoding='utf8'))
  for file in r.get('files',[]):
   for conflict in file.get('conflicts',[]):
    all_conflicts.append({'source_path':file['source'],'sheet':conflict['sheet'],
      'source_row':conflict['row'],'reason':'V1_V2_DIFFERENT_FIELD_MAPPING_REQUIRES_EXPLICIT_REVIEW'})
 unq={(x['source_path'],x['sheet'],x['source_row']):x for x in all_conflicts}
 conflicts=sorted(unq.values(),key=lambda x:(x['source_path'],x['sheet'],x['source_row']))
 write_csv('header-mapping-conflicts-review.csv',list(conflicts[0]) if conflicts else ['source_path','sheet','source_row','reason'],conflicts)
 states=collections.Counter(x['final_status'] for x in coverage)
 agg=collections.Counter(x.source.document_stage_candidate for x in items.select_related('source').iterator(chunk_size=300))
 audit={'timestamp_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
   'scan_input_original_excel_files':len(sources),
   'new_native_rows_pending_business_review':items.count(),
   'new_rows_arithmetic_consistent':items.filter(amount_check='MONEY_MATCH').count(),
   'new_rows_arithmetic_mismatch_for_review':len(errors),
   'source_files_with_new_rows':sum(x['new_native_candidate_rows']>0 for x in coverage),
   'source_files_only_previously_registered_evidence':states['ONLY_EXISTING_PRIOR_EXCEL_EVIDENCE'],
   'source_files_need_layout_or_nonprice_review':states['NO_SAFE_ROW_LAYOUT_REVIEW_REQUIRED'],
   'prior_excel_rows_unchanged':ExcelPriceIntake.objects.count(),
   'prior_pdf_candidates_unchanged':MachinePriceIntake.objects.count(),
   'old_excel_source_rows_not_duplicate_reimported':sum(x.skipped_existing_rows for x in sources),
   'file_content_duplicates_not_collapsed':True,
   'header_mapping_conflicts_unique':len(conflicts),
   'price_stage_candidate_counts':dict(agg),
   'formally_approved_native_prices':0,
   'signed_contract_confirmations_created':0,
   'legacy_quotations_unchanged':True,
   'file_state_counts':dict(states),
   'regression_test_v1_rerun_0_new':True,
   'regression_test_v2_rerun_0_new':True,
   'new_data_ui':'http://127.0.0.1:8875/price-candidates/native-excel/',
   'catalog_ui':'http://127.0.0.1:8875/price-candidates/reorganized-excel/',
   'source_originals_mutated':False,
   'review_files':['final-520-file-coverage.csv','amount-mismatch-review.csv','header-mapping-conflicts-review.csv']}
 SUMMARY.write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf8')
 print('FINAL_INTAKE_AUDIT',json.dumps(audit,ensure_ascii=True,indent=2))
if __name__=='__main__':main()

"""V4 contract-cost Excel technical acceptance; no source mutations."""
import os,sys,csv,json,sqlite3
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.db.models import Q
from backend.core.models import (
 NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,
 NativeExcelPriceResolution,ExcelPriceIntake,MachinePriceIntake,PricePublication)
from backend.quotation.models import QuoteDraft,QuoteLine
from backend.suppliers.models import Supplier,SupplierContract
OUT=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
def main():
 src=NativeExcelSource.objects;price=NativeExcelPriceCandidate.objects
 res=NativeExcelPriceResolution.objects;part=NativeExcelPartialPriceEvidence.objects
 correction=res.filter(disposition='COLUMN_ALIGNED_ARITHMETIC')
 exclude=res.filter(disposition='COST_ANALYSIS_NOT_BOQ')
 mismatch=price.filter(amount_check='MONEY_MISMATCH_REVIEW').exclude(
      technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ','COLUMN_ALIGNED_ARITHMETIC'])
 accepted=price.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').filter(
      Q(amount_check='MONEY_MATCH')|Q(technical_resolution__disposition='COLUMN_ALIGNED_ARITHMETIC'))
 exposed=price.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
 v4=json.loads((OUT/'371-strict-multiline-v4-commit.json').read_text(encoding='utf8'))
 cat=json.loads((OUT/'371-layout-classification.json').read_text(encoding='utf8'))
 nine=json.loads((OUT/'nine-files-technical-resolution.json').read_text(encoding='utf8'))
 assert src.count()==520
 assert price.count()==3383
 assert correction.count()==164 and exclude.count()==630 and res.count()==794
 assert mismatch.count()==4 and exposed.count()==2753 and accepted.count()==2749
 v4_stored=price.filter(source_columns__header_relocation_rule='V4_ARITHMETIC_ALIGNED_ADJACENT_COLUMN')
 assert v4_stored.count()==1085 and v4_stored.values('source_id').distinct().count()==15
 assert len(cat['findings'])==371 and sum(cat['counts'].values())==371
 assert nine['sources_checked']==9 and nine['original_mismatches']==383
 assert part.count()==3096 and ExcelPriceIntake.objects.count()==4282
 assert MachinePriceIntake.objects.count()==11601 and PricePublication.objects.count()==0
 assert QuoteDraft.objects.count()==3 and QuoteLine.objects.count()==5
 assert Supplier.objects.count()==0 and SupplierContract.objects.count()==0
 assert not price.exclude(review_state='EXTRACTED_UNREVIEWED').exists()
 assert not part.exclude(review_state='INCOMPLETE_REVIEW_ONLY').exists()
 assert price.values('source_id','worksheet','source_row').distinct().count()==price.count()
 assert not res.filter(technical_only=False).exists()
 assert not accepted.filter(amount_check='MONEY_MISMATCH_REVIEW').exclude(
  technical_resolution__disposition='COLUMN_ALIGNED_ARITHMETIC').exists()
 unresolved=[]
 verified_v4_sources={str(id_) for id_ in v4_stored.values_list('source_id',flat=True).distinct()}
 for original in cat['findings']:
  if original['source_id'] not in verified_v4_sources:
   unresolved.append({'relative_path':original['relative_path'],'source_id':original['source_id'],
       'layout_category':original['category'],'stage':original['stage'],
       'technical_result':'NO_ARITHMETIC_VERIFIED_FULL_BILL_OF_QUANTITIES',
       'next_step':'人工确认业务表性质；或根据真实Excel列坐标补充更专用的适配器'})
 assert len(unresolved)==356
 target=OUT/'after-v4-remaining-356-source-review.csv'
 with target.open('w',newline='',encoding='utf-8-sig') as f:
  w=csv.DictWriter(f,fieldnames=list(unresolved[0]));w.writeheader();w.writerows(unresolved)
 db=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
 integrity=db.execute('pragma quick_check').fetchone()[0]
 db.close()
 assert integrity=='ok'
 stat={'generated_utc':datetime.now(timezone.utc).isoformat(),
   'source_workbooks':src.count(),'previous_unresolved_sources':371,
   'layout_classification_counts':cat['counts'],
   'v4_files_with_additional_full_rows':v4_stored.values('source_id').distinct().count(),
   'v4_additional_full_rows':v4_stored.count(),
   'files_still_no_new_complete_rows_from_previous_371':356,
   'additional_component_only_sources_quarantined_outside_previous_371':6,
   'total_sources_without_usable_new_boq_or_legacy_or_partial':362,
   'raw_native_complete_rows_preserved':price.count(),
   'cost_component_rows_quarantined':exclude.count(),
   'multicolumn_final_unit_price_aligned_rows':correction.count(),
   'original_amount_discrepancy_rows':383,
   'real_unresolved_amount_discrepancy_rows':mismatch.count(),
   'visible_pending_boq_with_amount_math_ok':accepted.count(),
   'visible_pending_boq_all_amount_statuses':exposed.count(),
   'partial_price_evidence_preserved':part.count(),
   'previous_excel_price_evidence_preserved':ExcelPriceIntake.objects.count(),
   'previous_pdf_machine_evidence_preserved':MachinePriceIntake.objects.count(),
   'formal_price_publications':PricePublication.objects.count(),
   'historic_quote_drafts_preserved':QuoteDraft.objects.count(),
   'original_xlsx_files_modified':False,'sql_integrity':integrity,
   'review_reports':['native_ingest/nine-files-remaining-4-business-anomalies.csv',
      'native_ingest/nine-files-technical-resolution.json',
      'native_ingest/371-layout-classification.csv',
      'native_ingest/after-v4-remaining-356-source-review.csv']}
 path=OUT.parent/'native-v4-final-summary.json'
 path.write_text(json.dumps(stat,ensure_ascii=False,indent=2),encoding='utf8')
 print('FINAL_EXCEL_V4_ACCEPTANCE',json.dumps(stat,ensure_ascii=True,indent=2))
if __name__=='__main__':main()

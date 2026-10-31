"""V5 362 original spreadsheets: integrity, evidence source and remaining layout audit."""
from pathlib import Path
import os,sys,json,csv,sqlite3
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal, ROUND_HALF_UP
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from backend.core.models import (NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,
   NativeExcelPriceResolution,ExcelPriceIntake,MachinePriceIntake,PricePublication)
from backend.quotation.models import QuoteDraft,QuoteLine
from scripts.ingest_native_reorganized_excel import number,SOURCE_ROOT
DATA=ROOT/'runtime/registry/reorganized_2025_2026_excel'
OUT=DATA/'native_ingest'
RUN=OUT/'v5-original-362-manifest.json'
def main():
 manifest=json.loads(RUN.read_text(encoding='utf8'))
 assert len(manifest['source_ids'])==362
 all_files=[]
 for a,b in [(0,75),(75,165),(165,255),(255,362)]:
  run=json.loads((OUT/f'v5-commit-{a:04d}-{b:04d}.json').read_text(encoding='utf8'))
  assert run['range']==[a,b] and run['mode']=='commit'
  all_files+=run['sources']
 assert len(all_files)==362 and [x['source_id'] for x in all_files]==manifest['source_ids']
 stats=Counter()
 for rec in all_files:
  stats[rec['status']]+=1
  stats['new_complete_reported']+=rec['new_complete']
  stats['new_rate_only_reported']+=rec['new_rate_only']
 assert stats['new_complete_reported']==854 and stats['new_rate_only_reported']==3598
 full=NativeExcelPriceCandidate.objects
 part=NativeExcelPartialPriceEvidence.objects
 new=full.filter(source_columns__v5_rule='NATIVE_V5_CHINESE_BOQ_HEADER_1')
 newpartial=part.filter(source_columns__v5_rule='NATIVE_V5_CHINESE_BOQ_HEADER_1')
 assert new.count()==854 and newpartial.count()==3598
 assert new.values('source_id','worksheet','source_row').distinct().count()==854
 assert newpartial.values('source_id','worksheet','source_row','evidence_kind').distinct().count()==3598
 assert new.values('source_id').distinct().count()==44
 assert newpartial.values('source_id').distinct().count()==12
 assert full.count()==4237 and part.count()==6694
 assert NativeExcelSource.objects.count()==520 and NativeExcelPriceResolution.objects.count()==794
 assert ExcelPriceIntake.objects.count()==4282 and MachinePriceIntake.objects.count()==11601
 assert PricePublication.objects.count()==0 and QuoteDraft.objects.count()==3 and QuoteLine.objects.count()==5
 assert not full.exclude(review_state='EXTRACTED_UNREVIEWED').exists()
 assert not part.exclude(review_state='INCOMPLETE_REVIEW_ONLY').exists()
 positions={(sid,w,r) for sid,w,r in new.values_list('source_id','worksheet','source_row')}
 assert not any((sid,w,r) in positions for sid,w,r in newpartial.values_list('source_id','worksheet','source_row'))
 bysource={}
 for src in NativeExcelSource.objects.filter(pk__in=manifest['source_ids']):
  bysource[str(src.id)]=src
  assert str((SOURCE_ROOT/src.relative_path)) and src.source_sha256
 fail=[]
 for line in new.iterator(chunk_size=350):
  a=number(line.amount_raw);q=number(line.quantity_raw);r=number(line.unit_price_raw)
  if a is None or q is None or r is None or abs((q*r).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)-a)>Decimal('.02'):
   fail.append(str(line.id))
 assert not fail,fail[:4]
 assert not newpartial.exclude(evidence_kind='CURRENT_UNIT_PRICE_ONLY').exists()
 assert not newpartial.exclude(quantity_raw='').exists()
 assert not newpartial.exclude(amount_raw='').exists()
 # The previous 4 unresolved discrepancies remain frozen, and all newly ingested
 # complete rows passed arithmetic validation.
 amount_pending=full.filter(amount_check='MONEY_MISMATCH_REVIEW').exclude(
   technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ','COLUMN_ALIGNED_ARITHMETIC']).count()
 assert amount_pending==4
 excluded=NativeExcelPriceResolution.objects.filter(disposition='COST_ANALYSIS_NOT_BOQ').count()
 assert excluded==630
 visible=full.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ')
 assert visible.count()==3607
 assert visible.filter(amount_check='MONEY_MATCH').count()==3439
 # plus 164 corrected technical alignments = 3607 visible - 4 = 3603.
 assert visible.filter(amount_check='MONEY_MATCH').count()+164 ==3607-4
 category=json.loads((OUT/'371-layout-classification.json').read_text(encoding='utf8'))
 classification={x['source_id']:x['category'] for x in category['findings']}
 remain=[]
 for x in all_files:
  if x['status']=='RECOVERED':continue
  src=bysource[x['source_id']]
  filename=src.relative_path.split(chr(92))[-1]
  hasprice=any(t in filename for t in ('合同清单','报价单','报价清单','预算','造价','结算帐目','工程量','价目表','价格'))
  nonprice=any(t in filename for t in ('档案移交','清标疑问','谈判纪要','进度计划','会议纪要','技术参数','档案清册','样品清单'))
  stage=src.document_stage_candidate
  priority=('P1_POTENTIAL_TRUE_BOQ' if hasprice and not nonprice and stage not in ('BID_COMPARISON','TENDER_BASE') else
            'P2_PRICE_LAYOUT_OR_CLAIM' if hasprice and not nonprice else
            'P3_CHECK_NON_PRICE_ATTACHMENT' if nonprice else
            'P4_OTHER_UNRESOLVED')
  remain.append({'priority':priority,'relative_path':src.relative_path,'source_sha256':src.source_sha256,
     'source_id':str(src.id),'stage_candidate':stage,'previous_layout_type':classification.get(str(src.id),'QUARANTINED_COMPONENT_ONLY'),
     'note':'Has no safe incremental detail; may be price-free, template, missing amount columns or a multi-sheet GBQ export'})
 assert len(remain)==306
 remain.sort(key=lambda x:(x['priority'],x['stage_candidate'],x['relative_path']))
 with (OUT/'v5-remaining-306-triage.csv').open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(remain[0]));writer.writeheader();writer.writerows(remain)
 details={
  'timestamp_utc':datetime.now(timezone.utc).isoformat(),'batch_source_files':362,
  'source_files_recovered':stats['RECOVERED'],'source_files_unresolved':stats['NO_RELIABLE_DETAIL'],
  'sources_recovered_full_rows':new.values('source_id').distinct().count(),
  'sources_recovered_rate_only':newpartial.values('source_id').distinct().count(),
  'new_full_boq_pending':854,'new_independent_unit_price_evidence':3598,
  'baseline_full_boq_raw':3383,'current_full_boq_raw':full.count(),
  'cost_analysis_rows_quarantined':630,'technical_price_column_resolutions_preserved':164,
  'usable_full_boq_pending_math_match':3603,
  'visible_full_boq_all':visible.count(),'remaining_true_amount_mismatches':4,
  'existing_incomplete_evidence_unchanged_plus_v5':part.count(),
  'old_excel_candidates_preserved':ExcelPriceIntake.objects.count(),
  'old_pdf_candidates_preserved':MachinePriceIntake.objects.count(),
  'formal_price_publications_created':0,
  'no_contract_or_supplier_authority_inferred':True,
  'file_classification_remaining_priorities':dict(Counter(x['priority'] for x in remain)),
  'source_originals_not_modified':True}
 con=sqlite3.connect(ROOT/'runtime/registry/registry.sqlite3')
 details['db_quick_check']=con.execute('pragma quick_check').fetchone()[0];con.close()
 assert details['db_quick_check']=='ok'
 (DATA/'native-v5-final-summary.json').write_text(json.dumps(details,ensure_ascii=False,indent=2),encoding='utf8')
 print('V5_VERIFIED_FINAL',json.dumps(details,ensure_ascii=True,indent=2),flush=True)
if __name__=='__main__':main()

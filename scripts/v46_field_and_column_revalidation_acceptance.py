"""Immutable factual acceptance for 354-page row+unit OCR and 81-page column scope.
No source edits, business signoffs, or price publication permitted.
"""
import os,sys,sqlite3,json
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from backend.workbench.v9_queue_store import permitted_sources
from backend.workbench.pdf_auto_review_views import critical_pages
from backend.core.models import PricePublication
from backend.quotation.models import QuoteDraft,QuoteLine
M=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def run():
 machine=sqlite3.connect('file:'+M.resolve().as_posix()+'?mode=ro',uri=True)
 registry=sqlite3.connect('file:'+(ROOT/'runtime/registry/registry.sqlite3').resolve().as_posix()+'?mode=ro',uri=True)
 summary=machine.execute('SELECT count(*),sum(candidate_numeric_rows),sum(strict_name_unit_original_ROI),sum(wider_crop_field_corroboration),sum(remaining_name_unit_crop_conflicts),sum(machine_rows_not_targeted_for_GPU_name_unit) FROM v45_page_name_unit_auto_audit').fetchone()
 assert summary==(354,1290,674,15,234,367),summary
 cols=machine.execute('SELECT count(*),sum(submitted_rows),sum(audit_determined_rows),sum(other_named_comparative_rows),sum(still_ambiguous_column_rows) FROM v45_page_column_role_audit').fetchone()
 assert cols==(81,656,661,40,125),cols
 assert machine.execute('SELECT count(*) FROM v42_native_comparative_column_roles WHERE correct_contract_award_price_proven !=0 OR business_stage_human_verified !=0').fetchone()[0]==0
 assert machine.execute('SELECT count(*) FROM v43_page_census_reconciliation WHERE full_original_page_recall_proven !=0 OR price_approved !=0').fetchone()[0]==0
 assert machine.execute('SELECT count(*) FROM v45_page_name_unit_auto_audit WHERE source_full_row_recall_verified !=0 OR human_contract_price_approved !=0').fetchone()[0]==0
 assert machine.execute('SELECT count(*) FROM v45_page_column_role_audit WHERE source_business_award_proven !=0').fetchone()[0]==0
 manual,automatic=machine.execute('SELECT sum(manual_first),sum(1-manual_first) FROM v39_visual_adjusted_critical_actions').fetchone()
 assert (manual,automatic)==(282,436)
 assert PricePublication.objects.count()==0
 assert QuoteDraft.objects.count()==3 and QuoteLine.objects.count()==5
 assert machine.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert registry.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 rk=get_user_model().objects.get(username='RK');assert permitted_sources(rk.pk)
 req=RequestFactory().get('/machine-catalog/auto-review/critical/?queue=machine');req.user=rk
 assert critical_pages(req).status_code==200
 output={'verified_utc':datetime.now(timezone.utc).isoformat(),
   '354_missing_row_pages':summary[0],'geometric_candidate_rows_accounted_for':summary[1],
   'GPU_original_crop_strict_name_unit_consensus':summary[2],
   'GPU_wider_crop_additional_name_unit_consensus':summary[3],
   'still_disagreeing_name_unit':summary[4],
   'no_independent_GPU_name_unit_crop':summary[5],
   '81_comparative_column_pages':cols[0],'submitted_price_column_candidate_rows':cols[1],
   'audit_determined_price_column_candidate_rows':cols[2],
   'other_named_price_context_rows':cols[3],
   'remaining_partial_ambiguous_context_rows':cols[4],
   'original_718_manual_first_pages':manual,
   'original_718_machine_followup_first_pages':automatic,
   'formal_price_publications':0,
   'existing_quotation_drafts_preserved':QuoteDraft.objects.count(),
   'existing_quotation_lines_preserved':QuoteLine.objects.count(),
   'authorized_RK_machine_triage_view':'PASS','integrity':'PASS',
   'critical_limitations':'Machine numerical and OCR agreement cannot certify full page recall, real contract awards, source business authority, or signed historical price.'}
 path=M.parent/'V46-354-AND-81-COMPLETE-AUTOMATED-STAGE-ACCEPTANCE.json'
 path.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(output,ensure_ascii=False,indent=2))
 machine.close();registry.close()
if __name__=='__main__':run()

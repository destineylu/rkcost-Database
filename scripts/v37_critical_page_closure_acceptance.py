"""Accept evidence triage, not business price: cross-check every critical page.

Cannot mark a row/formal price approved. The V37 audit documents what remains
for machine follow-up and human contract/award decisions.
"""
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter
import sqlite3,json,os,sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from backend.core.models import PricePublication
CAT=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def main():
 db=sqlite3.connect('file:'+CAT.resolve().as_posix()+'?mode=ro',uri=True)
 critical=db.execute('select count(*) from v36_critical_page_automated_actions').fetchone()[0]
 routing=dict(db.execute('select action_route,count(*) from v36_critical_page_automated_actions group by action_route'))
 manual=db.execute('select sum(requires_manual_immediately) from v36_critical_page_automated_actions').fetchone()[0]
 auto=critical-manual
 old=db.execute("select count(*) from v31_page_review_packets where page_recall_action IN ('A_NEW_ROW_RECALL_GAP','B_FIELD_NUMERIC_CONFLICT','C_PRICE_COLUMN_OR_VENDOR_SCOPE')").fetchone()[0]
 missing=db.execute("select count(*) from v36_critical_page_automated_actions v left join v31_page_review_packets p ON p.source_sha256=v.source_sha256 and p.page=v.page where p.source_sha256 is null").fetchone()[0]
 vis=dict(db.execute('select analysis_outcome,count(*) from v35_independent_original_visual_comparison group by analysis_outcome'))
 rec=dict(db.execute('select classification,count(*) from v34_missing_row_candidate_reconciliation group by classification'))
 col=dict(db.execute('select semantic_route,count(*) from v34_price_column_semantic_evidence group by semantic_route'))
 shafiles=db.execute('select count(*) from v34_critical_source_provenance').fetchone()[0]
 assert critical==old==718 and auto==445 and manual==273 and missing==0
 assert sum(vis.values())==473 and vis.get('VISUAL_RERENDER_SIMILARITY_SUPPORTED')==466
 assert sum(rec.values())==2104 and rec.get('POSSIBLE_MISSING_ROW_DIGITS_RECORROBORATED')==1411
 assert sum(col.values())==3587 and shafiles==168
 assert db.execute('select count(*) from v36_critical_page_automated_actions where official_publication_approved!=0 OR source_row_completeness_verified!=0 OR item_unit_business_contract_verified!=0').fetchone()[0]==0
 assert db.execute('select count(*) from v34_price_column_semantic_evidence where approved_price_column!=0 OR supplier_award_verified!=0').fetchone()[0]==0
 assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert PricePublication.objects.count()==0
 result={'verified_utc':datetime.now(timezone.utc).isoformat(),
  'old_priority_pages':old,'current_manual_first_pages':manual,'current_machine_followup_first_pages':auto,
  'all_priority_pages_preserved':True,'original_PDFs_full_SHA_verified':shafiles,
  'source_raster_fresh_visual_comparisons':vis,
  'potential_missing_row_OCR_status':rec,'comparative_price_column_header_roles':col,
  'review_priority_routes':routing,
  'machine_and_human_future_tasks_are_not_removed':True,
  'formal_approved_history_prices':0,
  'caveat':'445 pages defer manual-first triage only; NONE is proven complete/price-awarded. All 718 remain auditable and future business checks remain necessary.'}
 out=CAT.parent/'V37-718-AUTOMATION-ACCEPTANCE.json'
 out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
 db.close()
if __name__=='__main__':main()

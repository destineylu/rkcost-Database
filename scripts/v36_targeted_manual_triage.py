"""V36 targeted priority for 718 pages, integrating fresh original-page images,
independent numeric OCR, staged missing lines and price header roles.

Priority is an ACTION QUEUE, not a certification or formal publication gate.
In particular "digit check done" still means source row completeness, item/unit,
contract stage and vendor award remain UNVERIFIED.
"""
from pathlib import Path
from datetime import datetime,timezone
from collections import Counter,defaultdict
import sqlite3,json
ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
CONFLICTS={'POSSIBLE_MISSING_ROW_NUMERIC_CONFLICT','POSSIBLE_EXISTING_ROW_OVERLAP_NOT_RESOLVED',
           'COMPARATIVE_OR_DUPLICATE_ROW_KEPT_QUARANTINED'}
def main():
 c=sqlite3.connect(DB);c.row_factory=sqlite3.Row
 sources=[dict(x) for x in c.execute("""SELECT * FROM v31_page_review_packets
 WHERE page_recall_action IN ('A_NEW_ROW_RECALL_GAP','B_FIELD_NUMERIC_CONFLICT','C_PRICE_COLUMN_OR_VENDOR_SCOPE')
 ORDER BY source_id,page""")]
 assert len(sources)==718
 candidate=defaultdict(Counter)
 for r in c.execute('SELECT source_sha256,page,classification,count(*) n FROM v34_missing_row_candidate_reconciliation GROUP BY source_sha256,page,classification'):
  candidate[(r['source_sha256'],r['page'])][r['classification']]=r['n']
 headers=defaultdict(Counter)
 for r in c.execute('SELECT source_sha256,page,semantic_route,count(*) n FROM v34_price_column_semantic_evidence GROUP BY source_sha256,page,semantic_route'):
  headers[(r['source_sha256'],r['page'])][r['semantic_route']]=r['n']
 images={(r['source_sha256'],r['page']):r['analysis_outcome'] for r in c.execute('SELECT * FROM v35_independent_original_visual_comparison')}
 source_pdf_verified={r[0] for r in c.execute('SELECT source_sha256 FROM v34_critical_source_provenance WHERE pdf_full_sha_valid=1')}
 assert len(source_pdf_verified)==168
 c.executescript("""CREATE TABLE IF NOT EXISTS v36_critical_page_automated_actions(
  source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,source_id TEXT NOT NULL,
  original_action TEXT NOT NULL,
  fresh_original_pdf_verified INTEGER NOT NULL CHECK(fresh_original_pdf_verified=1),
  independent_raster_visual_status TEXT NOT NULL,
  independently_OCR_agreed_possible_new_lines INTEGER NOT NULL,
  unresolved_candidate_overlap_or_duplicate INTEGER NOT NULL,
  OCR_numeric_conflict_candidate_lines INTEGER NOT NULL,
  quote_header_aligned_records INTEGER NOT NULL,
  quote_header_ambiguous_records INTEGER NOT NULL,
  partial_nonprice_column_records INTEGER NOT NULL,
  action_route TEXT NOT NULL,requires_manual_immediately INTEGER NOT NULL
      CHECK(requires_manual_immediately IN (0,1)),
  source_row_completeness_verified INTEGER NOT NULL CHECK(source_row_completeness_verified=0),
  item_unit_business_contract_verified INTEGER NOT NULL CHECK(item_unit_business_contract_verified=0),
  official_publication_approved INTEGER NOT NULL CHECK(official_publication_approved=0),
  PRIMARY KEY(source_sha256,page));
 CREATE INDEX IF NOT EXISTS idx_v36_priority_action ON v36_critical_page_automated_actions(requires_manual_immediately DESC,action_route,source_id,page);""")
 counts=Counter();per_type=defaultdict(Counter);new=0
 c.execute('BEGIN IMMEDIATE')
 for p in sources:
  sha=p['source_sha256'];page=p['page'];key=(sha,page)
  rc=candidate[key];hc=headers[key];image=images.get(key,'NO_PRIOR_INDEPENDENT_RASTER')
  good=rc['POSSIBLE_MISSING_ROW_DIGITS_RECORROBORATED']
  overlap=rc['POSSIBLE_EXISTING_ROW_OVERLAP_NOT_RESOLVED']+rc['COMPARATIVE_OR_DUPLICATE_ROW_KEPT_QUARANTINED']
  numeric_conflict=rc['POSSIBLE_MISSING_ROW_NUMERIC_CONFLICT']
  aligned=hc['QUOTE_COL_NUMERIC_HEADER_ALIGNED_AWARD_UNVERIFIED']
  ambiguous=hc['QUOTE_COL_UNCLEAR_COLUMN_HEADER']
  partial=hc['NONPRICE_OR_PARTIAL_COLUMN_UNFIT_FOR_APPROVED_PRICE']
  kind=p['page_recall_action']
  if kind=='A_NEW_ROW_RECALL_GAP':
   if image!='VISUAL_RERENDER_SIMILARITY_SUPPORTED':
    route='SOURCE_RASTER_VISUAL_EXCEPTION_NEEDS_TARGETED_REVIEW';manual=1
   elif numeric_conflict:
    route='NUMERIC_CROP_DISAGREEMENT_NEEDS_TARGETED_REVIEW';manual=1
   elif overlap:
    route='SOURCE_ROW_DUPLICATE_OR_PRICE_VARIANT_UNDECIDED';manual=1
   elif good>0:
    route='MACHINE_NUMERIC_RECOVERY_FINISHED_RECALL_STILL_OPEN';manual=0
   else:
    route='SOURCE_PRICE_ROW_RECALL_STILL_UNPROVEN';manual=1
  elif kind=='B_FIELD_NUMERIC_CONFLICT':
   route='SOURCE_PDF_NUMERIC_COLUMN_CONFLICT_FOCUSED_RECHECK';manual=1
  else:
   if ambiguous or partial:
    route='MULTI_PRICE_COLUMNS_SEMANTIC_OR_SCOPE_UNRESOLVED';manual=0
   else:
    route='QUOTE_HEADER_ALIGNED_BUT_VENDOR_AWARD_UNVERIFIED';manual=1
  val=(sha,page,p['source_id'],kind,1,image,good,overlap,numeric_conflict,aligned,ambiguous,partial,route,manual,0,0,0)
  old=c.execute('SELECT * FROM v36_critical_page_automated_actions WHERE source_sha256=? AND page=?',key).fetchone()
  if old:
   if tuple(old)!=val:raise RuntimeError('Old action changed without new version')
  else:c.execute('INSERT INTO v36_critical_page_automated_actions VALUES('+','.join('?' for _ in val)+')',val);new+=1
  counts[route]+=1;per_type[kind][route]+=1
 c.commit()
 manual=c.execute('SELECT sum(requires_manual_immediately),sum(case when requires_manual_immediately=0 then 1 else 0 end) FROM v36_critical_page_automated_actions').fetchone()
 assert manual[0]+manual[1]==718
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 report={'utc':datetime.now(timezone.utc).isoformat(),
  'total_original_critical_pages':718,'new_automated_action_rows':new,
  'action_distribution':dict(counts),'by_old_critical_type':{k:dict(v) for k,v in per_type.items()},
  'manual_immediate_review_queue_pages':manual[0],
  'automated_followup_first_pages':manual[1],
  'pages_final_completeness_business_truth_verified':0,
  'historical_prices_approved':0,
  'method_note':'Deferring manual review means machine tasks remain, not that source row recall, name/unit, correct price column, award or contract authority have been proven.'}
 (DB.parent/'V36-718-CRITICAL-PAGE-ACTIONS.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2))
 c.close()
if __name__=='__main__':main()

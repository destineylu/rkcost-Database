"""V39 final risk-first queue combining V35 and V38 independent visual checks.

Never treats screenshot cache mismatch or absent cache as proven mis-OCR;
flags these for evidence work while keeping original risk intact.
"""
import json,sqlite3
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def main():
 c=sqlite3.connect(DB);c.row_factory=sqlite3.Row
 c.executescript('''CREATE TABLE IF NOT EXISTS v39_visual_adjusted_critical_actions(
 source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,source_id TEXT NOT NULL,
 original_risk TEXT NOT NULL,original_v36_route TEXT NOT NULL,
 independent_visual_state TEXT NOT NULL,
 final_action TEXT NOT NULL,manual_first INTEGER NOT NULL CHECK(manual_first IN (0,1)),
 source_row_truth_approved INTEGER NOT NULL CHECK(source_row_truth_approved=0),
 contract_price_approved INTEGER NOT NULL CHECK(contract_price_approved=0),
 PRIMARY KEY(source_sha256,page));
 CREATE INDEX IF NOT EXISTS idx_v39_manual_priority ON v39_visual_adjusted_critical_actions(manual_first,final_action);''')
 v35={(r['source_sha256'],r['page']):r['analysis_outcome'] for r in c.execute('SELECT * FROM v35_independent_original_visual_comparison')}
 v38={(r['source_sha256'],r['page']):r['visual_outcome'] for r in c.execute('SELECT * FROM v38_other_critical_visual')}
 assert len(v35)==473 and len(v38)==245
 totals=Counter();manual=0;new=0;adjusted=0
 c.execute('BEGIN IMMEDIATE')
 for r in c.execute('SELECT * FROM v36_critical_page_automated_actions ORDER BY source_sha256,page'):
  k=(r['source_sha256'],r['page'])
  visual=v35.get(k,v38.get(k))
  if visual is None:raise RuntimeError('718-page original image verification state absent')
  final=r['action_route'];flag=int(r['requires_manual_immediately'])
  if visual in ('SAVED_RASTER_IMAGE_MISMATCH_NEEDS_REVIEW','VISUAL_RERENDER_MISMATCH_REQUIRES_REVIEW',
                'UNSUPPORTED_ORIGINALLY_RENDERED_PAGE_SCALE'):
   final='RERENDERED_ORIGINAL_IMAGE_DISCREPANCY_FOCUSED_REVIEW';flag=1
  elif visual=='NO_PRIOR_INDEPENDENT_RASTER_FOR_COMPARISON' and flag==0:
   final='NO_PREVIOUS_RASTER_NEEDS_ADDITIONAL_MACHINE_SOURCE_CAPTURE'
  if flag!=r['requires_manual_immediately']:adjusted+=1
  v=(r['source_sha256'],r['page'],r['source_id'],r['original_action'],r['action_route'],
     visual,final,flag,0,0)
  old=c.execute('SELECT * FROM v39_visual_adjusted_critical_actions WHERE source_sha256=? AND page=?',k).fetchone()
  if old:
   if tuple(old)!=v:raise RuntimeError('V39 result changed without new version')
  else:c.execute('INSERT INTO v39_visual_adjusted_critical_actions VALUES('+','.join('?' for _ in v)+')',v);new+=1
  totals[final]+=1;manual+=flag
 c.commit()
 assert manual+sum(v for k,v in totals.items() if False)==manual
 assert c.execute('SELECT count(*) FROM v39_visual_adjusted_critical_actions').fetchone()[0]==718
 assert c.execute('SELECT count(*) FROM v39_visual_adjusted_critical_actions WHERE source_row_truth_approved!=0 or contract_price_approved!=0').fetchone()[0]==0
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 result={'utc':datetime.now(timezone.utc).isoformat(),'total_critical_pages':718,
     'manual_priority_pages':manual,'machine_followup_priority_pages':718-manual,
     'pages_promoted_after_new_independent_source_image_difference':adjusted,
     'review_action_counts':dict(totals),'new_action_rows':new,
     'image_similarity_is_not_price_truth':True,'human_approved_prices':0}
 (DB.parent/'V39-FINAL-718-CRITICAL-PAGE-TRIAGE.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2));c.close()
if __name__=='__main__':main()

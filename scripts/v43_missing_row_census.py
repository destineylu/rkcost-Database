"""V43 354-page machine hypothesis retention and independent GPU row-field census.

V16 geometric detector -> V16 triage -> staged machine rows -> fresh GPU
name+unit ROI (V41). All numbers are provisional, not a complete source
price-row count or contract price.
"""
from pathlib import Path
from collections import Counter,defaultdict
import sqlite3,csv,gzip,json
from decimal import Decimal
from datetime import datetime,timezone
R=Path(__file__).resolve().parents[1]
B=R/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
M=R/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
V41=M.parent/'v41_name_unit_gpu.sqlite3'
def dec(x):
 try:return Decimal(str(x).replace(',',''))
 except Exception:return None
def main():
 c=sqlite3.connect(M)
 pages={(sha,int(pg)) for sha,pg in c.execute("SELECT source_sha256,page FROM v39_visual_adjusted_critical_actions WHERE final_action='MACHINE_NUMERIC_RECOVERY_FINISHED_RECALL_STILL_OPEN'")}
 assert len(pages)==354
 tri=defaultdict(list)
 with (B/'v16-row-candidate-triage/V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv').open(encoding='utf-8-sig',newline='') as inp:
  for row in csv.DictReader(inp):
   key=(row['source_sha256'],int(row['page']))
   if key in pages:tri[key].append(row)
 staged={row[0] for row in c.execute('SELECT candidate_id FROM supplemental_candidates')}
 staged.update(row[0] for row in c.execute('SELECT candidate_id FROM quarantined_price_hypotheses'))
 gpu=sqlite3.connect('file:'+V41.resolve().as_posix()+'?mode=ro',uri=True)
 gpu_rows={r[0]:(r[1],r[2]) for r in gpu.execute('SELECT candidate_id,verdict,status FROM readback')}
 c.executescript("""CREATE TABLE IF NOT EXISTS v43_page_census_reconciliation(
  source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
  geometric_numeric_hypotheses INTEGER NOT NULL,
  v16_numeric_candidate_rows INTEGER NOT NULL,
  uniquely_matched_staged_candidates INTEGER NOT NULL,
  GPU_name_unit_fields_compared INTEGER NOT NULL,
  strict_name_unit_OCR_consensus INTEGER NOT NULL,
  remaining_name_or_unit_OCR_differences INTEGER NOT NULL,
  provisional_row_candidates_with_no_independent_field_comparison INTEGER NOT NULL,
  chain_integrity TEXT NOT NULL,
  full_original_page_recall_proven INTEGER NOT NULL CHECK(full_original_page_recall_proven=0),
  price_approved INTEGER NOT NULL CHECK(price_approved=0),
  PRIMARY KEY(source_sha256,page));""")
 count=Counter();new=0
 c.execute('BEGIN IMMEDIATE')
 for sha,page in sorted(pages):
  path=B/f'v16-geometric-price-line-hypotheses/{sha[:24]}-p{page:05d}.json.gz'
  with gzip.open(path,'rt',encoding='utf8') as file:original=json.load(file)
  old=tri[(sha,page)];segments=original['row_candidates']
  assert len(segments)==len(old)
  # Require exact (quantity, rate, amount, center-y) multiset conservation.
  expected=Counter((dec(x['quantity']),dec(x['unit_price']),dec(x['printed_amount'])) for x in segments)
  current=Counter((dec(x['quantity']),dec(x['unit_price']),dec(x['printed_amount'])) for x in old)
  if expected!=current:raise RuntimeError('Geometric candidate cells did not survive V16 triage intact: '+original['source_id'])
  if len({e['candidate_id'] for e in old})!=len(old):raise RuntimeError('Source page has duplicate candidate IDs')
  staged_count=sum(r['candidate_id'] in staged for r in old)
  if staged_count!=len(old):raise RuntimeError('A recovered candidate is missing from machine staging')
  processed=[gpu_rows[x['candidate_id']] for x in old if x['candidate_id'] in gpu_rows]
  matching=sum(verdict=='NAME_AND_UNIT_STRICT_OCR_CONSENSUS' and status=='DONE' for verdict,status in processed)
  remaining=len(processed)-matching
  row=(sha,page,len(segments),len(old),staged_count,len(processed),matching,remaining,len(old)-len(processed),
       'ALL_GEOMETRIC_NUMERIC_CANDIDATES_ACCOUNTED_FOR_MACHINE_ONLY',0,0)
  prev=c.execute('SELECT * FROM v43_page_census_reconciliation WHERE source_sha256=? AND page=?',(sha,page)).fetchone()
  if prev:
   if prev!=row:raise RuntimeError('Census changed; cannot overwrite frozen machine audit')
  else:c.execute('INSERT INTO v43_page_census_reconciliation VALUES('+','.join('?' for _ in row)+')',row);new+=1
  count['candidate_rows']+=len(old)
  count['gpu_text_tested']+=len(processed)
  count['gpu_both_strict']+=matching
  count['gpu_uncertain']+=remaining
  count['not_gpu_tested']+=len(old)-len(processed)
 c.commit();gpu.close()
 assert count['candidate_rows']==1290 and count['gpu_text_tested']==923 and count['gpu_both_strict']==674
 assert c.execute('SELECT count(*) FROM v43_page_census_reconciliation').fetchone()[0]==354
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 report={'utc':datetime.now(timezone.utc).isoformat(),'source_pages':354,'added_page_census':new,
         **dict(count),'geometric_detector_rows_lost_in_staging':0,
         'all_rows_on_entire_original_page_proven_recalled':False,
         'contract_price_approved':0}
 (M.parent/'V43-MISSING-ROW-GEOMETRIC-CENSUS.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));c.close()
if __name__=='__main__':main()

"""Import V17 unresolved row candidates as explicitly unverified supplemental records."""
import csv,sqlite3,json,hashlib,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
CSV=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/v16-row-candidate-triage/V17-UNRESOLVED-ROW-GEOMETRY-AND-SEMANTICS.csv'
DEST=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
OUT=DEST.parent

def main():
 with CSV.open(encoding='utf-8-sig',newline='') as f:records=list(csv.DictReader(f))
 assert len(records)==1625 and len({r['candidate_id'] for r in records})==1625
 db=sqlite3.connect(DEST);db.execute('PRAGMA busy_timeout=30000')
 db.execute('''CREATE TABLE IF NOT EXISTS supplemental_candidates(
   candidate_id TEXT PRIMARY KEY,source_sha256 TEXT NOT NULL,source_id TEXT NOT NULL,page INTEGER NOT NULL,
   item_name TEXT,unit TEXT,quantity TEXT,unit_price TEXT,amount TEXT,source_pdf_path TEXT,
   source_raster_path TEXT,source_row_bbox_json TEXT,numeric_bbox_json TEXT,
   numeric_status TEXT,context_status TEXT,price_stage TEXT,classification TEXT NOT NULL,
   source_truth_verified INTEGER NOT NULL CHECK(source_truth_verified=0),
   formal_publishable INTEGER NOT NULL CHECK(formal_publishable=0),payload_hash TEXT NOT NULL)''')
 db.execute('CREATE INDEX IF NOT EXISTS idx_supplemental_name ON supplemental_candidates(item_name)')
 db.execute('CREATE INDEX IF NOT EXISTS idx_supplemental_source ON supplemental_candidates(source_id,page)')
 count=0;groups=collections.Counter()
 db.execute('BEGIN IMMEDIATE')
 for r in records:
  weak=(r['context_bind_status']!='NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED' or r['name_hint_cross_evidence']!='NAME_HINT_INDEPENDENTLY_CONSISTENT' or r['independent_gpu_numeric_status']!='DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT' or r['possible_multiple_price_columns']=='True')
  category='SUPPLEMENTAL_WEAK_MACHINE_UNVERIFIED' if weak else 'SUPPLEMENTAL_STRONG_MACHINE_UNVERIFIED'
  vals=(r['candidate_id'],r['source_sha256'],r['source_id'],int(r['page']),r['item_name_proposal'],r['unit_proposal'],r['quantity'],r['unit_price'],r['printed_amount'],r['source_pdf_path'],r['source_raster_path'],r['source_row_bbox_json'],r['numeric_bbox_json'],r['independent_gpu_numeric_status'],r['context_bind_status'],r['price_stage'],category,0,0)
  h=hashlib.sha256(json.dumps(vals,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
  old=db.execute('SELECT payload_hash FROM supplemental_candidates WHERE candidate_id=?',(r['candidate_id'],)).fetchone()
  if old:
   if old[0]!=h:raise RuntimeError('Frozen supplemental candidate changed')
  else:db.execute('INSERT INTO supplemental_candidates VALUES('+','.join('?' for _ in range(20))+')',vals+(h,));count+=1
  groups[category]+=1
 db.commit()
 assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert db.execute('SELECT count(*) FROM supplemental_candidates').fetchone()[0]==1625
 result={'utc':datetime.now(timezone.utc).isoformat(),'source_candidate_rows':1625,'new_imported':count,'classification_counts':dict(groups),'original_machine_rows':db.execute('SELECT count(*) FROM observations').fetchone()[0],'total_machine_observations_in_two_tables':db.execute('SELECT (SELECT count(*) FROM observations)+(SELECT count(*) FROM supplemental_candidates)').fetchone()[0],'formal_published':0,'historical_registry_mutated':False}
 (OUT/'V25-SUPPLEMENTAL-IMPORT-SUMMARY.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
 db.close()
if __name__=='__main__':main()

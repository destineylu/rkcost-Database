"""V34 – 718 priority pages: independently re-check source PDF and saved source-page
raster hashes, reconcile all 2104 proposed missing/alternate rows with independent
GPU numeric crop reads, and distinguish quoted/comparative column roles.

NO candidate is made an awarded or approved price. Never OCR the whole 14265 pages.
"""
from pathlib import Path
from datetime import datetime,timezone
import csv,hashlib,json,sqlite3,collections
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def csvrows(rel):
 with (BASE/rel).open(encoding='utf-8-sig',newline='') as f:
  return list(csv.DictReader(f))
def sha256(path):
 digest=hashlib.sha256()
 with Path(path).open('rb') as inp:
  for piece in iter(lambda:inp.read(4*1024*1024),b''):digest.update(piece)
 return digest.hexdigest()
def main():
 c=sqlite3.connect(DB);c.row_factory=sqlite3.Row
 critical={(x['source_sha256'],int(x['page'])):dict(x) for x in c.execute(
  "SELECT * FROM v31_page_review_packets WHERE page_recall_action IN ('A_NEW_ROW_RECALL_GAP','B_FIELD_NUMERIC_CONFLICT','C_PRICE_COLUMN_OR_VENDOR_SCOPE')")}
 assert len(critical)==718
 sources={x['source_sha256']:x['source_file'] for x in c.execute('SELECT source_sha256,source_file FROM record_quality')}
 raster_db=sqlite3.connect('file:'+(BASE/'v17-original-row-evidence/v17-row-evidence.sqlite3').resolve().as_posix()+'?mode=ro',uri=True)
 raster_db.row_factory=sqlite3.Row
 page_summary={(x['source_sha'],int(x['page'])):dict(x) for x in raster_db.execute(
    'SELECT source_sha,page,raster_path,expected_sha,actual_sha,status,checked_utc FROM page_evidence')}
 raster_db.close()
 assert len(page_summary)==473
 code_audits=csvrows('v22-comparative-header-binding/V22-COMPARATIVE-3587-HEADER-ROLE-EVIDENCE.csv')
 triple_candidates=csvrows('v16-row-candidate-triage/V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv')
 independent={r['candidate_id']:r for r in csvrows('v16-row-candidate-triage/V16-2104-NUMERIC-CROP-INDEPENDENT-OCR.csv')}
 assert len(code_audits)==3587 and len(triple_candidates)==2104 and len(independent)==2104
 stage={x['candidate_id']:'RECOVERED_UNVERIFIED' for x in c.execute('SELECT candidate_id FROM supplemental_candidates')}
 stage.update({x['candidate_id']:'QUARANTINED_OTHER_PRICE_OR_DUPLICATE' for x in c.execute('SELECT candidate_id FROM quarantined_price_hypotheses')})
 assert len(stage)==2104
 c.executescript("""CREATE TABLE IF NOT EXISTS v34_critical_source_provenance(
   source_sha256 TEXT PRIMARY KEY,verified_pdf_sha TEXT NOT NULL,
   pdf_full_sha_valid INTEGER NOT NULL CHECK(pdf_full_sha_valid=1),
   source_file_bytes INTEGER NOT NULL,hash_utc TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS v34_critical_raster_provenance(
   source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,raster_sha TEXT NOT NULL,
   source_pdf_sha256 TEXT NOT NULL,verified INTEGER NOT NULL CHECK(verified=1),
   PRIMARY KEY(source_sha256,page));
 CREATE TABLE IF NOT EXISTS v34_missing_row_candidate_reconciliation(
   candidate_id TEXT PRIMARY KEY,source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
   matched_machine_category TEXT NOT NULL,registry_machine_state TEXT NOT NULL,
   saved_gpu_crops TEXT NOT NULL,saved_gpu_amount_check TEXT NOT NULL,
   raster_current_verified INTEGER NOT NULL CHECK(raster_current_verified=1),
   original_pdf_current_verified INTEGER NOT NULL CHECK(original_pdf_current_verified=1),
   classification TEXT NOT NULL,source_row_name_unit_verified INTEGER NOT NULL CHECK(source_row_name_unit_verified=0),
   business_price_approved INTEGER NOT NULL CHECK(business_price_approved=0));
 CREATE TABLE IF NOT EXISTS v34_price_column_semantic_evidence(
   draft_id TEXT PRIMARY KEY,source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
   header_price_role TEXT NOT NULL,header_amount_role TEXT NOT NULL,
   column_classification TEXT NOT NULL,semantic_route TEXT NOT NULL,
   supplier_award_verified INTEGER NOT NULL CHECK(supplier_award_verified=0),
   approved_price_column INTEGER NOT NULL CHECK(approved_price_column=0));
 CREATE INDEX IF NOT EXISTS idx_v34_candidate_recall ON v34_missing_row_candidate_reconciliation(source_sha256,page,classification);
 CREATE INDEX IF NOT EXISTS idx_v34_comparative_scope ON v34_price_column_semantic_evidence(source_sha256,page,semantic_route);""")
 used_shas={sha for sha,page in critical}
 file_counts=collections.Counter()
 c.execute('BEGIN IMMEDIATE')
 for sha in sorted(used_shas):
  p=Path(sources[sha])
  if not p.is_file():raise RuntimeError('Original source PDF absent: '+sha)
  actual=sha256(p)
  if actual!=sha:raise RuntimeError('Original PDF changed: '+sha)
  val=(sha,actual,p.stat().st_size,datetime.now(timezone.utc).isoformat())
  old=c.execute('SELECT verified_pdf_sha,source_file_bytes FROM v34_critical_source_provenance WHERE source_sha256=?',(sha,)).fetchone()
  if old and tuple(old)!=(actual,p.stat().st_size):raise RuntimeError('Source PDF state changed')
  if not old:
   c.execute('INSERT INTO v34_critical_source_provenance VALUES(?,?,?,?,?)',(sha,actual,1,p.stat().st_size,val[-1]))
  file_counts['source_pdfs_rehashed']+=1
 raster_valid={}
 for (sha,page),summary in page_summary.items():
  if (sha,page) not in critical:raise RuntimeError('V17 old raster page not in new priority set')
  target=Path(summary['raster_path'])
  expected=summary['expected_sha']
  if not target.is_file():raise RuntimeError('Source page raster missing')
  actual=sha256(target)
  if actual!=expected or summary['status']!='HASH_MATCH' or summary['actual_sha']!=expected:
   raise RuntimeError('Source page raster changed: '+sha+':'+str(page))
  raster_valid[(sha,page)]=True
  old=c.execute('SELECT raster_sha,source_pdf_sha256 FROM v34_critical_raster_provenance WHERE source_sha256=? AND page=?',(sha,page)).fetchone()
  if old and tuple(old)!=(expected,sha):raise RuntimeError('Old raster state changed')
  if not old:c.execute('INSERT INTO v34_critical_raster_provenance VALUES(?,?,?,?,1)',(sha,page,expected,sha))
  file_counts['source_page_raster_rehashed']+=1
 classes=collections.Counter()
 for r in triple_candidates:
  id_=r['candidate_id'];x=independent[id_];sha=r['source_sha256'];page=int(r['page'])
  if (sha,page) not in raster_valid:raise RuntimeError('No fresh raster hash for recovered candidate')
  role=r['match_category'];location=stage[id_]
  agrees=x['all_three_fields_agree']=='True'
  numeric_ok=x['gpu_arithmetic_check']=='GPU_CROP_TRIPLE_ARITHMETIC_PASS' and x['gpu_numeric_parse_complete']=='True'
  if role=='NO_EXISTING_ROW_MATCH_POSSIBLE_NEW_LINE' and location=='RECOVERED_UNVERIFIED':
   category=('POSSIBLE_MISSING_ROW_DIGITS_RECORROBORATED' if agrees and numeric_ok
             else 'POSSIBLE_MISSING_ROW_NUMERIC_CONFLICT')
  elif location=='QUARANTINED_OTHER_PRICE_OR_DUPLICATE':
   category='COMPARATIVE_OR_DUPLICATE_ROW_KEPT_QUARANTINED'
  else:category='POSSIBLE_EXISTING_ROW_OVERLAP_NOT_RESOLVED'
  record=(id_,sha,page,role,location,x['all_three_fields_agree'],x['gpu_arithmetic_check'],1,1,category,0,0)
  old=c.execute('SELECT * FROM v34_missing_row_candidate_reconciliation WHERE candidate_id=?',(id_,)).fetchone()
  if old and tuple(old)!=record:raise RuntimeError('Candidate recovery changed silently: '+id_)
  if not old:c.execute('INSERT INTO v34_missing_row_candidate_reconciliation VALUES('+','.join('?' for _ in record)+')',record)
  classes[category]+=1
 colclasses=collections.Counter()
 for r in code_audits:
  if (r['source_sha256'],int(r['page'])) not in critical:continue
  role=r['classification']
  if role=='QUOTE_COLUMN_HEADERS_SEMANTICALLY_ALIGNED_NOT_AWARD':
   route='QUOTE_COL_NUMERIC_HEADER_ALIGNED_AWARD_UNVERIFIED'
  elif role=='QUOTE_COLUMN_HEADER_AMBIGUOUS':
   route='QUOTE_COL_UNCLEAR_COLUMN_HEADER'
  else:route='NONPRICE_OR_PARTIAL_COLUMN_UNFIT_FOR_APPROVED_PRICE'
  rec=(r['draft_id'],r['source_sha256'],int(r['page']),r['price_header_role'],r['amount_header_role'],role,route,0,0)
  old=c.execute('SELECT * FROM v34_price_column_semantic_evidence WHERE draft_id=?',(r['draft_id'],)).fetchone()
  if old and tuple(old)!=rec:raise RuntimeError('Frozen column semantics changed')
  if not old:c.execute('INSERT INTO v34_price_column_semantic_evidence VALUES('+','.join('?' for _ in rec)+')',rec)
  colclasses[route]+=1
 c.commit()
 report={
  'utc':datetime.now(timezone.utc).isoformat(),
  'critical_source_pages':len(critical),'critical_PDF_source_files_fully_rehashed':file_counts['source_pdfs_rehashed'],
  'critical_row_source_rasters_fully_rehashed':file_counts['source_page_raster_rehashed'],
  'independent_GPU_OCR_candidate_rows_reconciled':len(triple_candidates),
  'restored_candidate_rows_already_in_machine_staging':len([r for r in triple_candidates if r['candidate_id'] in stage and stage[r['candidate_id']]=='RECOVERED_UNVERIFIED']),
  'candidate_classification_counts':dict(classes),'comparison_column_counts':dict(colclasses),
  'price_columns_final_award_confirmed':0,'manual_history_prices_approved':0,
  'automatic_authoritative_row_recoveries':0,
  'interpretation':'Possible missing rows are pre-existing machine staging candidates; fresh SHA and two independent OCR reads support numeric triplets but do not prove missing item names/units/contract price stage or full page recall.'}
 (DB.parent/'V34-CRITICAL-PAGE-SOURCE-RECOVERY-AUDIT.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 print(json.dumps(report,ensure_ascii=False,indent=2))
 c.close()
if __name__=='__main__':main()

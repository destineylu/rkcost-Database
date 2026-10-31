"""Complete non-destructive machine-evidence import; never grant price approval.

1. Verify SHA256 for every PDF referenced by the machine catalogue.
2. Preserve all 479 deferred numeric hypotheses in quarantine.
3. Attach 188 staged name/unit repair proposals without overwriting OCR.
4. Produce auditable pre-publication summary and conservation invariants.
"""
from __future__ import annotations
import csv,hashlib,json,sqlite3,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
V=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
LEDGER=V/'v16-all-1349-source-ledger.sqlite3'
CAT=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
OUT=CAT.parent

def read_csv(name):
 with (V/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def digest_file(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for part in iter(lambda:f.read(4*1024*1024),b''):h.update(part)
 return h.hexdigest()
def immutable_insert(con,table,pk_column,values):
 existing=con.execute(f'SELECT * FROM {table} WHERE {pk_column}=?',(values[0],)).fetchone()
 if existing:
  if tuple(existing)!=tuple(values):raise RuntimeError('Frozen machine evidence changed: '+values[0])
  return False
 con.execute(f'INSERT INTO {table} VALUES('+','.join('?' for _ in values)+')',values)
 return True

def main():
 led=sqlite3.connect(f'file:{LEDGER.resolve().as_posix()}?mode=ro',uri=True)
 source={sha:(f,bytes_,mtime) for sha,f,bytes_,mtime in led.execute('''SELECT s.sha,s.source_file,p.verified_file_bytes,p.verified_mtime_ns FROM sources s JOIN source_provenance_checks p ON s.sha=p.source_sha WHERE p.source_pdf_sha256_valid=1''')}
 assert len(source)==1349
 con=sqlite3.connect(CAT);con.execute('PRAGMA busy_timeout=30000')
 originals=con.execute('SELECT count(*) FROM observations').fetchone()[0]
 supplemental=con.execute('SELECT count(*) FROM supplemental_candidates').fetchone()[0]
 assert (originals,supplemental)==(9976,1625)
 referred={sha for (sha,) in con.execute('SELECT source_sha256 FROM observations UNION SELECT source_sha256 FROM supplemental_candidates')}
 assert referred<=source.keys()
 # Real SHA256, not OCR confidence or file metadata, for every source that contributes a candidate.
 hashes=[];bytes_checked=0
 for sha in sorted(referred):
  path_str,_,_=source[sha];file=Path(path_str)
  if not file.is_file():raise RuntimeError('Source PDF no longer present: '+str(file))
  stat=file.stat();actual=digest_file(file)
  if actual!=sha:raise RuntimeError('Source PDF SHA256 mismatch: '+str(file))
  bytes_checked+=stat.st_size;hashes.append((sha,str(file),stat.st_size,datetime.now(timezone.utc).isoformat(),'SHA256_RECHECK_MATCH'))
 quarantined=read_csv('v16-row-candidate-triage/V16-ALTERNATE-PRICE-OR-ADJUSTMENT-COLUMNS.csv')
 quarantined += read_csv('v16-row-candidate-triage/V16-DUPLICATE-PRIMARY-ROW-HYPOTHESES.csv')
 assert len(quarantined)==479 and len({r['candidate_id'] for r in quarantined})==479
 assert len({x[0] for x in con.execute('SELECT candidate_id FROM supplemental_candidates')}&{r['candidate_id'] for r in quarantined})==0
 repairs=read_csv('v18-targeted-semantic-repair/V18-COMPLETE-FIELD-REPAIR-PROPOSALS-NOT-APPROVED.csv')
 gpu=read_csv('v18-gpu-local-field-recheck/V18-GPU-REPAIR-PROPOSALS-NOT-APPROVED.csv')
 assert len(repairs)==158 and len(gpu)==30
 assert not ({r['candidate_id'] for r in repairs}&{r['candidate_id'] for r in gpu})
 assert set(r['candidate_id'] for r in repairs+gpu)<=set(r[0] for r in con.execute('SELECT candidate_id FROM supplemental_candidates'))
 con.executescript('''CREATE TABLE IF NOT EXISTS source_hash_rechecks(
 source_sha256 TEXT PRIMARY KEY,source_file TEXT NOT NULL,source_bytes INTEGER NOT NULL,
 checked_utc TEXT NOT NULL,status TEXT NOT NULL CHECK(status='SHA256_RECHECK_MATCH'));
 CREATE TABLE IF NOT EXISTS quarantined_price_hypotheses(
 candidate_id TEXT PRIMARY KEY,source_sha256 TEXT NOT NULL,source_id TEXT NOT NULL,page INTEGER NOT NULL,
 item_hint TEXT,quantity TEXT,unit_price TEXT,printed_amount TEXT,
 machine_match_category TEXT NOT NULL,source_pdf_path TEXT,source_raster_path TEXT,
 evidence_json TEXT NOT NULL,review_state TEXT NOT NULL CHECK(review_state='QUARANTINED_NOT_NEW_PRICE'),
 formal_publishable INTEGER NOT NULL CHECK(formal_publishable=0));
 CREATE INDEX IF NOT EXISTS idx_quarantine_source ON quarantined_price_hypotheses(source_id,page);
 CREATE TABLE IF NOT EXISTS proposed_field_repairs(
 candidate_id TEXT PRIMARY KEY,repair_origin TEXT NOT NULL,
 proposed_item_name TEXT NOT NULL,proposed_unit TEXT NOT NULL,
 proposed_specification TEXT NOT NULL,evidence_image TEXT,
 proposal_status TEXT NOT NULL CHECK(proposal_status='MACHINE_PROPOSAL_NOT_VERIFIED'),
 approved_as_historical_price INTEGER NOT NULL CHECK(approved_as_historical_price=0));
 CREATE INDEX IF NOT EXISTS idx_repair_origin ON proposed_field_repairs(repair_origin);''')
 added=collections.Counter()
 con.execute('BEGIN IMMEDIATE')
 for record in hashes:
  old=con.execute('SELECT source_sha256,source_file,source_bytes,status FROM source_hash_rechecks WHERE source_sha256=?',(record[0],)).fetchone()
  # Rechecks intentionally refresh the timestamp. Path, bytes, sha, status must remain stable.
  if old:
   if old!=(record[0],record[1],record[2],record[4]):raise RuntimeError('Source hash evidence changed unexpectedly')
   con.execute('UPDATE source_hash_rechecks SET checked_utc=? WHERE source_sha256=?',(record[3],record[0]))
  else:
   con.execute('INSERT INTO source_hash_rechecks VALUES(?,?,?,?,?)',record);added['sha']+=1
 for row in quarantined:
  evidence={k:row.get(k,'') for k in ('candidate_evidence_gzip','numeric_box_json','header_json','triage_reason','match_category','best_existing_name','best_existing_kind','matched_price_column')}
  vals=(row['candidate_id'],row['source_sha256'],row['source_id'],int(row['page']),row.get('item_hint',''),row['quantity'],row['unit_price'],row['printed_amount'],row['match_category'],row['source_pdf_path'],row['source_raster_path'],json.dumps(evidence,ensure_ascii=False,sort_keys=True),'QUARANTINED_NOT_NEW_PRICE',0)
  if immutable_insert(con,'quarantined_price_hypotheses','candidate_id',vals):added['quarantine']+=1
 for record in repairs:
  vals=(record['candidate_id'],'V18_GEOMETRIC_FIELD_REPAIR',record['project_name'],record['unit'],record['specification'],record['evidence_image'],'MACHINE_PROPOSAL_NOT_VERIFIED',0)
  if immutable_insert(con,'proposed_field_repairs','candidate_id',vals):added['repair']+=1
 for record in gpu:
  vals=(record['candidate_id'],'V18_GPU_FIELD_REPAIR',record['proposed_name'],record['proposed_unit'],'',record['evidence_image'],'MACHINE_PROPOSAL_NOT_VERIFIED',0)
  if immutable_insert(con,'proposed_field_repairs','candidate_id',vals):added['repair']+=1
 con.commit()
 results={'utc':datetime.now(timezone.utc).isoformat(),'independently_sha256_rechecked_source_pdfs':len(hashes),'source_pdf_bytes_checked':bytes_checked,'original_machine_drafts':originals,'missing_line_machine_candidates':supplemental,'quarantined_non_new_price_hypotheses':con.execute('SELECT count(*) FROM quarantined_price_hypotheses').fetchone()[0],'recoverable_field_repair_proposals':con.execute('SELECT count(*) FROM proposed_field_repairs').fetchone()[0],'total_numeric_hypotheses_accounted_for':con.execute('SELECT count(*) FROM supplemental_candidates').fetchone()[0]+con.execute('SELECT count(*) FROM quarantined_price_hypotheses').fetchone()[0],'inserted_this_run':dict(added),'db_integrity':con.execute('PRAGMA quick_check').fetchone()[0],'source_business_price_truth_confirmed':0,'officially_published_prices':0,'official_registry_modified':False,'full_1349_source_coverage_is_not_implied':True}
 assert results['quarantined_non_new_price_hypotheses']==479 and results['recoverable_field_repair_proposals']==188 and results['total_numeric_hypotheses_accounted_for']==2104 and results['db_integrity']=='ok'
 assert con.execute('SELECT count(*) FROM proposed_field_repairs WHERE approved_as_historical_price<>0').fetchone()[0]==0
 (OUT/'V27-MACHINE-INGESTION-SOURCE-AND-REPAIR-SUMMARY.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(results,ensure_ascii=False,indent=2))
 con.close();led.close()
if __name__=='__main__':main()

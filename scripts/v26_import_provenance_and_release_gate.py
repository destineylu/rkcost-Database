"""Attach existing source integrity attestations, classify price context, and assess formal release gate. No human signoff is fabricated."""
import sqlite3,json,collections,re
from pathlib import Path
from datetime import datetime,timezone
R=Path(__file__).resolve().parents[1]
BASE=R/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
LEDGER=BASE/'v16-all-1349-source-ledger.sqlite3'
CAT=R/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
OUT=CAT.parent

def main():
 src=sqlite3.connect('file:'+LEDGER.resolve().as_posix()+'?mode=ro',uri=True)
 origins={sha:(path,valid,when) for sha,path,valid,when in src.execute('''SELECT s.sha,s.source_file,p.source_pdf_sha256_valid,p.verified_utc FROM sources s JOIN source_provenance_checks p ON p.source_sha=s.sha''')}
 assert len(origins)==1349
 db=sqlite3.connect(CAT);db.execute('PRAGMA busy_timeout=30000')
 db.executescript('''CREATE TABLE IF NOT EXISTS record_quality(
 record_kind TEXT NOT NULL,record_id TEXT NOT NULL,source_sha256 TEXT NOT NULL,
 source_file TEXT NOT NULL,source_hash_previously_verified INTEGER NOT NULL,
 source_hash_verified_utc TEXT NOT NULL,price_role TEXT NOT NULL,field_readiness TEXT NOT NULL,
 contract_price_stage_verified INTEGER NOT NULL CHECK(contract_price_stage_verified=0),
 source_row_truth_verified INTEGER NOT NULL CHECK(source_row_truth_verified=0),
 eligible_for_formal_publication INTEGER NOT NULL CHECK(eligible_for_formal_publication=0),
 PRIMARY KEY(record_kind,record_id));
 CREATE INDEX IF NOT EXISTS idx_quality_role ON record_quality(price_role,field_readiness);
 CREATE INDEX IF NOT EXISTS idx_quality_source ON record_quality(source_sha256);''')
 records=[('draft',)+r for r in db.execute('SELECT draft_id,source_sha256,item_name,unit,quantity,unit_price,amount,evidence_json FROM observations')]
 records += [('supplement',)+r for r in db.execute("SELECT candidate_id,source_sha256,item_name,unit,quantity,unit_price,amount,'' FROM supplemental_candidates")]
 assert len(records)==11601
 stats=collections.Counter();added=0
 db.execute('BEGIN IMMEDIATE')
 for kind,ident,sha,name,unit,q,rate,amount,ev in records:
  if sha not in origins:raise RuntimeError('Source missing from ledger '+sha)
  path,valid,verified=origins[sha]
  if not valid:raise RuntimeError('Source hash not previously verified '+sha)
  try: obj=json.loads(ev or '{}')
  except (ValueError,TypeError):obj={}
  typ=str(obj.get('record_type') or '').upper()
  if typ in ('COMPARATIVE_PRICE','VENDOR_SWITCH_QUOTE'):role='COMPARATIVE_NOT_AWARDED'
  elif any(x in typ for x in ('COST_COMPONENT','AMOUNT_ONLY','RATE_ONLY','RECURRING')):role='SPECIAL_NOT_NORMALIZED'
  elif kind=='supplement':role='PRICE_STAGE_UNRESOLVED'
  else:role='CONTRACT_PRICE_STAGE_UNVERIFIED'
  ready='MACHINE_FIELDS_PRESENT_SOURCE_TRUTH_PENDING' if all(str(x or '').strip() for x in (name,unit,q,rate,amount)) else 'INCOMPLETE_MACHINE_FIELDS'
  vals=(kind,ident,sha,path,1,verified,role,ready,0,0,0)
  old=db.execute('SELECT * FROM record_quality WHERE record_kind=? AND record_id=?',(kind,ident)).fetchone()
  if old:
   if old!=vals:raise RuntimeError('Previously attached provenance changed')
  else:db.execute('INSERT INTO record_quality VALUES('+','.join('?' for _ in vals)+')',vals);added+=1
  stats[(role,ready)]+=1
 db.commit()
 assert db.execute('SELECT count(*) FROM record_quality').fetchone()[0]==11601
 assert db.execute('SELECT count(*) FROM record_quality WHERE eligible_for_formal_publication=1').fetchone()[0]==0
 assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 result={'utc':datetime.now(timezone.utc).isoformat(),'source_integrity_previously_verified':1349,'source_integrity_not_rehashed_this_run':True,'machine_catalog_records_with_provenance':11601,'newly_attached':added,'price_classification_and_completeness':{k[0]+' / '+k[1]:v for k,v in stats.items()},'eligible_formal_publication':0,'formal_published':0,'drawing_images_rechecked':0,'original_registry_mutated':False,'blockers':['source row/field truth not certified','contract price stage not verified','formal approval evidence missing']}
 (OUT/'V26-SOURCE-QUALITY-AND-RELEASE-GATE.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
 db.close();src.close()
if __name__=='__main__':main()

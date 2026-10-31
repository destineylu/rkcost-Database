"""Fast searchable machine-only price import. Never impersonates human approval."""
import sqlite3,json,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
B=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
SOURCE=B/'machine-drafts.sqlite3'
OUT=ROOT/'runtime/registry/machine-price-catalog';OUT.mkdir(parents=True,exist_ok=True)
DEST=OUT/'machine-price-catalog.sqlite3'

def main():
 src=sqlite3.connect('file:'+SOURCE.resolve().as_posix()+'?mode=ro',uri=True)
 dest=sqlite3.connect(DEST)
 dest.execute('PRAGMA busy_timeout=30000')
 dest.executescript('''CREATE TABLE IF NOT EXISTS observations(
  draft_id TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL,source_id TEXT NOT NULL,page INTEGER NOT NULL,
  item_name TEXT, specification TEXT,unit TEXT,quantity TEXT,unit_price TEXT,amount TEXT,
  arithmetic_status TEXT,original_review_status TEXT,evidence_json TEXT NOT NULL,
  ingestion_status TEXT NOT NULL CHECK(ingestion_status='MACHINE_UNVERIFIED'),
  human_confirmed INTEGER NOT NULL CHECK(human_confirmed=0),formal_publishable INTEGER NOT NULL CHECK(formal_publishable=0));
  CREATE INDEX IF NOT EXISTS idx_machine_catalog_name ON observations(item_name);
  CREATE INDEX IF NOT EXISTS idx_machine_catalog_source ON observations(source_id,page);
  CREATE INDEX IF NOT EXISTS idx_machine_catalog_sha ON observations(source_sha256,page);''')
 data=list(src.execute('SELECT draft_id,source_sha256,source_id,page_number,item_name,project_feature,unit,quantity,unit_price,amount,arithmetic_status,review_status,evidence_json FROM machine_row_drafts'))
 assert len(data)==9976 and len({x[0] for x in data})==9976
 dest.execute('BEGIN IMMEDIATE');new=0
 for a in data:
  previous=dest.execute('SELECT source_sha256,source_id,page,item_name,specification,unit,quantity,unit_price,amount,arithmetic_status,original_review_status,evidence_json FROM observations WHERE draft_id=?',(a[0],)).fetchone()
  if previous is not None:
   if previous!=a[1:]:raise RuntimeError('Frozen machine row changed: '+a[0])
   continue
  dest.execute('INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',a+('MACHINE_UNVERIFIED',0,0));new+=1
 dest.commit()
 total=dest.execute('SELECT count(*) FROM observations').fetchone()[0]
 assert total==9976 and dest.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert dest.execute('SELECT count(*) FROM observations WHERE human_confirmed<>0 OR formal_publishable<>0').fetchone()[0]==0
 status={'utc':datetime.now(timezone.utc).isoformat(),'machine_price_observations_imported':total,'newly_imported':new,'distinct_source_pdfs':dest.execute('SELECT count(DISTINCT source_sha256) FROM observations').fetchone()[0],'verified_historical_prices':0,'drawing_pages_required_for_review':0,'original_registry_mutated':False,'search_index_ready':True,'catalog_path':str(DEST),'notice':'Machine price candidate catalog is not the confirmed historical price database.'}
 (OUT/'V24-MACHINE-CATALOG-IMPORT-SUMMARY.json').write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(status,ensure_ascii=False,indent=2))
 dest.close();src.close()
if __name__=='__main__':main()

"""V20 idempotent typed quarantine for all non-standard pricing structures."""
from __future__ import annotations
import csv,sqlite3,json,hashlib,collections
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
SRC=BASE/'v20-special-price-structure-gates/V20-4532-SPECIAL-PRICE-TYPED-QUEUE.csv'
OUT=BASE/'v20-special-price-structure-gates'
DB=OUT/'v20-special-price-typed-quarantine.sqlite3'
def main():
 with SRC.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
 assert len(rows)==4532 and len({x['draft_id'] for x in rows})==len(rows)
 db=sqlite3.connect(DB);db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA busy_timeout=30000')
 db.execute('''CREATE TABLE IF NOT EXISTS special_price_rows(
 draft_id TEXT PRIMARY KEY,source_id TEXT NOT NULL,source_sha TEXT NOT NULL,page INTEGER NOT NULL,
 record_type TEXT NOT NULL,family TEXT NOT NULL,stage TEXT NOT NULL,
 original_row_payload TEXT NOT NULL,source_evidence_fingerprint TEXT NOT NULL,
 approval TEXT NOT NULL CHECK(approval='NOT_APPROVED'),
 source_truth_verified INTEGER NOT NULL CHECK(source_truth_verified=0),
 formal_publishable INTEGER NOT NULL CHECK(formal_publishable=0))''')
 db.execute('CREATE INDEX IF NOT EXISTS idx_typed_family_source ON special_price_rows(family,source_sha,page)')
 inserted=0
 for r in rows:
  stable={k:r[k] for k in r if k not in ('source_truth_verified','official_publishable','approval')}
  payload=json.dumps(stable,ensure_ascii=False,separators=(',',':'),sort_keys=True)
  h=hashlib.sha256(payload.encode('utf8')).hexdigest()
  prior=db.execute('SELECT source_evidence_fingerprint FROM special_price_rows WHERE draft_id=?',(r['draft_id'],)).fetchone()
  if prior:
   if prior[0]!=h:raise RuntimeError('Special record changed; refusing silent override: '+r['draft_id'])
   continue
  db.execute('INSERT INTO special_price_rows VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(r['draft_id'],r['source_id'],r['source_sha256'],
    int(r['page']),r['record_type'],r['family'],r['stage'],payload,h,'NOT_APPROVED',0,0));inserted+=1
 db.commit()
 assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert db.execute('SELECT count(*) FROM special_price_rows').fetchone()[0]==4532
 assert db.execute('SELECT count(*) FROM special_price_rows WHERE formal_publishable!=0 OR approval!="NOT_APPROVED"').fetchone()[0]==0
 out=dict(timestamp=datetime.now(timezone.utc).isoformat(),typed_special_rows=4532,added=inserted,
  families=dict(db.execute('SELECT family,count(*) FROM special_price_rows GROUP BY family')),
  database_quick_check='ok',source_truth_verified=0,formal_publishable=0,registry_unchanged=True)
 (OUT/'V20-TYPED-QUARANTINE-STATUS.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(out,ensure_ascii=False,indent=2))
 db.close()
if __name__=='__main__':main()

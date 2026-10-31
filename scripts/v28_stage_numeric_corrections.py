"""Stage existing GPU numeric correction hypotheses without rewriting printed values."""
from __future__ import annotations
import csv,sqlite3,json,collections
from decimal import Decimal,InvalidOperation
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
CSV=BASE/'v21-ocr-exception-gpu-rowstrips/V21-323-GPU-NUMERIC-CROSSCHECK.csv'
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def main():
 with CSV.open(encoding='utf-8-sig',newline='') as f:records=list(csv.DictReader(f))
 assert len(records)==323
 proposed=[x for x in records if x['state']=='GPU_ARITHMETIC_SUPPORTED_CORRECTION_HYPOTHESIS_NOT_SOURCE_TRUTH']
 assert len(proposed)==98
 c=sqlite3.connect(DB)
 c.execute('''CREATE TABLE IF NOT EXISTS proposed_numeric_repairs(
 draft_id TEXT PRIMARY KEY,proposal_json TEXT NOT NULL,source_state TEXT NOT NULL,
 source_truth_verified INTEGER NOT NULL CHECK(source_truth_verified=0),
 is_approved_price INTEGER NOT NULL CHECK(is_approved_price=0))''')
 refs={r[0] for r in c.execute('SELECT draft_id FROM observations')}
 inserted=0
 c.execute('BEGIN IMMEDIATE')
 for row in proposed:
  assert row['draft_id'] in refs and row['source_truth_verified']=='False' and row['approved']=='False'
  d=json.loads(row['correction_hypothesis'])
  assert 0<len(d)<=3 and set(d)<={'quantity','unit_price','amount'}
  for value in d.values():
   assert isinstance(value,str) and Decimal(value).is_finite()
  payload=json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(',',':'))
  values=(row['draft_id'],payload,row['state'],0,0)
  prev=c.execute('SELECT * FROM proposed_numeric_repairs WHERE draft_id=?',(row['draft_id'],)).fetchone()
  if prev:
   if prev!=values:raise RuntimeError('Frozen GPU repair changed: '+row['draft_id'])
  else:c.execute('INSERT INTO proposed_numeric_repairs VALUES(?,?,?,?,?)',values);inserted+=1
 c.commit()
 assert c.execute('SELECT count(*) FROM proposed_numeric_repairs').fetchone()[0]==98
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 summary={'utc':datetime.now(timezone.utc).isoformat(),'GPU_numeric_correction_hypotheses_staged':98,'newly_staged':inserted,'source_truth_confirmed':0,'formal_published':0,'source_machine_rows_unchanged':True}
 (DB.parent/'V28-GPU-NUMERIC-REPAIR-STAGING.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2));c.close()
if __name__=='__main__':main()

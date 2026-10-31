"""Prepare machine candidates for explicit source review without falsely approving prices.

Read original candidate values, price context class, repair flags and source SHA checks.
Never modifies the formal Django price registry or overrides original OCR values.
"""
from __future__ import annotations
import json,sqlite3,hashlib,collections
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'

def numeric(value):
 try:
  d=Decimal(str(value).replace(',','').replace('¥','').replace('￥','').strip())
  return d if d.is_finite() else None
 except (InvalidOperation,ValueError,TypeError):return None

def main():
 db=sqlite3.connect(DB);db.row_factory=sqlite3.Row
 db.executescript('''CREATE TABLE IF NOT EXISTS pdf_price_publication_preflight(
  kind TEXT NOT NULL,record_id TEXT NOT NULL,source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
  machine_field_hash TEXT NOT NULL,preflight_status TEXT NOT NULL,
  blocking_reasons_json TEXT NOT NULL,assessed_utc TEXT NOT NULL,
  formally_approved INTEGER NOT NULL CHECK(formally_approved=0),
  PRIMARY KEY(kind,record_id));
 CREATE INDEX IF NOT EXISTS idx_preflight_status ON pdf_price_publication_preflight(preflight_status,source_sha256,page);''')
 quality={(r['record_kind'],r['record_id']):dict(r) for r in db.execute('SELECT * FROM record_quality')}
 sha_valid={r['source_sha256'] for r in db.execute("SELECT source_sha256 FROM source_hash_rechecks WHERE status='SHA256_RECHECK_MATCH'")}
 field_repair={r[0] for r in db.execute('SELECT candidate_id FROM proposed_field_repairs')}
 numeric_repair={r[0] for r in db.execute('SELECT draft_id FROM proposed_numeric_repairs')}
 rows=[('draft',dict(r)) for r in db.execute('SELECT * FROM observations')]
 rows += [('supplement',dict(r)) for r in db.execute('SELECT * FROM supplemental_candidates')]
 assert len(rows)==11601 and len(quality)==len(rows)
 status_counts=collections.Counter();flag_counts=collections.Counter();first_pass=0
 db.execute('BEGIN IMMEDIATE')
 for kind,r in rows:
  ident=r['draft_id'] if kind=='draft' else r['candidate_id']
  q=quality[(kind,ident)]
  vals=[str(r.get(z) or '') for z in ('item_name','unit','quantity','unit_price','amount')]
  f_hash=hashlib.sha256(json.dumps([kind,ident,r['source_sha256'],int(r['page'])]+vals,ensure_ascii=False,separators=(',',':')).encode('utf8')).hexdigest()
  flags=[]
  if r['source_sha256'] not in sha_valid:flags.append('SOURCE_SHA_NOT_RECHECKED')
  if q['field_readiness']!='MACHINE_FIELDS_PRESENT_SOURCE_TRUTH_PENDING':flags.append('INCOMPLETE_MACHINE_FIELDS')
  if q['price_role'] not in ('CONTRACT_PRICE_STAGE_UNVERIFIED','PRICE_STAGE_UNRESOLVED'):
   flags.append('NOT_PLAIN_SINGLE_PRICE_CONTEXT')
  if ident in field_repair:flags.append('FIELD_REPAIR_NOT_RESOLVED')
  if ident in numeric_repair:flags.append('NUMERIC_REPAIR_NOT_RESOLVED')
  if kind=='supplement' and r.get('numeric_status')!='DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT':
   flags.append('INDEPENDENT_NUMERIC_READ_NOT_AGREED')
  parsed=[numeric(r[z]) for z in ('quantity','unit_price','amount')]
  if any(d is None for d in parsed):flags.append('PRICE_NUMERICS_NOT_PARSEABLE')
  else:
   a,b,c=parsed
   if a<=0 or b<0 or c<0:flags.append('NON_POSITIVE_OR_NEGATIVE_PRICE_FIELDS')
   if abs(a*b-c)>Decimal('0.025'):flags.append('QUANTITY_TIMES_RATE_NOT_AMOUNT')
  state='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT' if not flags else 'MACHINE_PREFLIGHT_HOLD'
  if not flags:first_pass+=1
  status_counts[state]+=1
  for reason in flags:flag_counts[reason]+=1
  signature=json.dumps(sorted(set(flags)),ensure_ascii=False,separators=(',',':'))
  existing=db.execute('SELECT source_sha256,page,machine_field_hash,preflight_status,blocking_reasons_json FROM pdf_price_publication_preflight WHERE kind=? AND record_id=?',(kind,ident)).fetchone()
  desired=(r['source_sha256'],int(r['page']),f_hash,state,signature)
  if existing:
   if tuple(existing)!=desired:raise RuntimeError('Source machine record or preflight state changed: '+ident)
  else:
   db.execute('INSERT INTO pdf_price_publication_preflight VALUES(?,?,?,?,?,?,?,?,0)',(kind,ident,r['source_sha256'],int(r['page']),f_hash,state,signature,datetime.now(timezone.utc).isoformat()))
 db.commit()
 assert db.execute('SELECT count(*) FROM pdf_price_publication_preflight').fetchone()[0]==11601
 assert db.execute('SELECT count(*) FROM pdf_price_publication_preflight WHERE formally_approved!=0').fetchone()[0]==0
 assert db.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 report=dict(utc=datetime.now(timezone.utc).isoformat(),candidate_rows=len(rows),machine_preflight_review_priority_rows=first_pass,
  held_for_machine_quality=len(rows)-first_pass,status_counts=dict(status_counts),reason_counts=dict(flag_counts),
  business_stage_verified=0,original_row_truth_approved=0,actual_formal_publications=0,
  note='Preflight only proves machine-field internal consistency plus a previously SHA-verified source; it is not source row truth or approved prices.')
 (DB.parent/'PDF-PRICE-PUBLICATION-PREFLIGHT.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));db.close()
if __name__=='__main__':main()

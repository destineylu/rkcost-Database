"""V45 page-level readout for 354 recovered-row and 81 multi-price-column pages.

Frozen machine evidence only; never changes the official Registry.
"""
from pathlib import Path
import sqlite3,json,collections
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
GPU41=DB.parent/'v41_name_unit_gpu.sqlite3'
GPU44=DB.parent/'v44_widecrop_gpu.sqlite3'
def main():
 c=sqlite3.connect(DB)
 g41=sqlite3.connect('file:'+GPU41.resolve().as_posix()+'?mode=ro',uri=True)
 g44=sqlite3.connect('file:'+GPU44.resolve().as_posix()+'?mode=ro',uri=True)
 first={r[0]:r[1] for r in g41.execute('SELECT candidate_id,verdict FROM readback')}
 second={r[0]:r[1] for r in g44.execute('SELECT candidate_id,result FROM retry')}
 assert len(first)==923 and len(second)==249
 assert sum(v=='NAME_AND_UNIT_STRICT_OCR_CONSENSUS' for v in first.values())==674
 assert sum(v=='WIDER_CROP_CORROBORATES_PREVIOUS_NAME_UNIT' for v in second.values())==15
 bypage=collections.defaultdict(collections.Counter)
 for ident,sha,pg in c.execute('SELECT candidate_id,source_sha256,page FROM v34_missing_row_candidate_reconciliation'):
  if ident in first:
   x=bypage[(sha,pg)]
   if first[ident]=='NAME_AND_UNIT_STRICT_OCR_CONSENSUS':x['strong']+=1
   elif second.get(ident)=='WIDER_CROP_CORROBORATES_PREVIOUS_NAME_UNIT':x['wider']+=1
   else:x['unresolved']+=1
 pages={tuple(r[:2]):(r[2],r[3]) for r in c.execute('SELECT source_sha256,page,geometric_numeric_hypotheses,v16_numeric_candidate_rows FROM v43_page_census_reconciliation')}
 assert len(pages)==354
 c.executescript("""CREATE TABLE IF NOT EXISTS v45_page_name_unit_auto_audit(
  source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
  candidate_numeric_rows INTEGER NOT NULL,
  strict_name_unit_original_ROI INTEGER NOT NULL,
  wider_crop_field_corroboration INTEGER NOT NULL,
  remaining_name_unit_crop_conflicts INTEGER NOT NULL,
  machine_rows_not_targeted_for_GPU_name_unit INTEGER NOT NULL,
  source_full_row_recall_verified INTEGER NOT NULL CHECK(source_full_row_recall_verified=0),
  human_contract_price_approved INTEGER NOT NULL CHECK(human_contract_price_approved=0),
  PRIMARY KEY(source_sha256,page));
 CREATE TABLE IF NOT EXISTS v45_page_column_role_audit(
  source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
  submitted_rows INTEGER NOT NULL,audit_determined_rows INTEGER NOT NULL,
  other_named_comparative_rows INTEGER NOT NULL,
  still_ambiguous_column_rows INTEGER NOT NULL,
  source_business_award_proven INTEGER NOT NULL CHECK(source_business_award_proven=0),
  PRIMARY KEY(source_sha256,page));""")
 field_totals=collections.Counter();role_totals=collections.Counter();new=0
 c.execute('BEGIN IMMEDIATE')
 for (sha,pg),(num,triage) in pages.items():
  x=bypage[(sha,pg)]
  raw=triage-x['strong']-x['wider']-x['unresolved']
  if raw<0:raise RuntimeError('Field audit count exceeds staged numeric rows')
  row=(sha,pg,triage,x['strong'],x['wider'],x['unresolved'],raw,0,0)
  prev=c.execute('SELECT * FROM v45_page_name_unit_auto_audit WHERE source_sha256=? AND page=?',(sha,pg)).fetchone()
  if prev:
   if prev!=row:raise RuntimeError('Frozen field recheck record changed')
  else:c.execute('INSERT INTO v45_page_name_unit_auto_audit VALUES('+','.join('?' for _ in row)+')',row);new+=1
  field_totals.update({'numeric_rows':triage,'strong':x['strong'],'wide':x['wider'],
                       'uncertain':x['unresolved'],'untested':raw})
 columns=collections.defaultdict(collections.Counter)
 for sha,pg,role,n in c.execute('SELECT source_sha256,page,source_column_role,count(*) FROM v42_native_comparative_column_roles GROUP BY source_sha256,page,source_column_role'):
  columns[(sha,pg)][role]=n
 assert len(columns)==81
 for (sha,pg),x in columns.items():
  submitted=x['SUBMITTED_FOR_AUDIT_PRICE_COLUMN']
  audited=x['AUDIT_DETERMINED_PRICE_COLUMN_NOT_CONTRACT_AWARD']
  other=sum(v for k,v in x.items() if k in ('REFERENCE_ONLY_PRICE','NAMED_VENDOR_OR_OTHER_PRICE_SCOPE_UNAWARDED','CUSTOMER_QUOTE_NOT_AWARD'))
  unknown=sum(v for k,v in x.items() if k not in ('SUBMITTED_FOR_AUDIT_PRICE_COLUMN','AUDIT_DETERMINED_PRICE_COLUMN_NOT_CONTRACT_AWARD','REFERENCE_ONLY_PRICE','NAMED_VENDOR_OR_OTHER_PRICE_SCOPE_UNAWARDED','CUSTOMER_QUOTE_NOT_AWARD'))
  row=(sha,pg,submitted,audited,other,unknown,0)
  previous=c.execute('SELECT * FROM v45_page_column_role_audit WHERE source_sha256=? AND page=?',(sha,pg)).fetchone()
  if previous:
   if previous!=row:raise RuntimeError('Frozen column audit changed')
  else:c.execute('INSERT INTO v45_page_column_role_audit VALUES('+','.join('?' for _ in row)+')',row);new+=1
  role_totals.update({'submitted':submitted,'audited':audited,'other':other,'ambiguous':unknown})
 c.commit()
 assert sum(field_totals.values())==1290*2
 assert (field_totals['strong'],field_totals['wide'],field_totals['uncertain'],field_totals['untested'])==(674,15,234,367)
 assert c.execute('SELECT count(*) FROM v45_page_name_unit_auto_audit').fetchone()[0]==354
 assert c.execute('SELECT count(*) FROM v45_page_column_role_audit').fetchone()[0]==81
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 output={'utc':datetime.now(timezone.utc).isoformat(),'354_missing_row_source_pages':354,
     'source_page_staged_numeric_candidates':1290,
     'independently_strict_name_unit_ocr':674,
     'second_crop_variant_additional_name_unit_consensus':15,
     'remaining_name_unit_ocr_disagreements':234,
     'no_independent_GPU_name_unit_readback':367,
     'comparative_original_pdf_pages':81,'comparable_price_rows':sum(role_totals.values()),
     'column_stage_counts':dict(role_totals),'pages_review_packages_integrated':435,
     'source_complete_price_row_recall_verified':0,
     'formally_published_prices':0,'interpretation':'Source printed column role is not evidence of accepted or signed contract unit price.'}
 (DB.parent/'V45-354-PLUS-81-AUTOMATED-EVIDENCE-SUMMARY.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(output,ensure_ascii=False,indent=2))
 c.close();g41.close();g44.close()
if __name__=='__main__':main()

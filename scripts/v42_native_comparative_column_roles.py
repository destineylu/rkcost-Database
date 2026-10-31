"""V42: rebind ambiguous comparative-price columns to ORIGINAL native PDF
top header group (送审/审定/预算价 or vendor), without guessing awarded price.
Source is fresh original native PyMuPDF and saved column binding.
"""
from pathlib import Path
from collections import Counter,defaultdict
import sqlite3,json,pymupdf
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def context_type(s):
 s=''.join(str(s).split())
 if s=='送审':return 'SUBMITTED_FOR_AUDIT_PRICE_COLUMN'
 if s=='审定':return 'AUDIT_DETERMINED_PRICE_COLUMN_NOT_CONTRACT_AWARD'
 if s=='预算价':return 'BUDGET_REFERENCE_PRICE'
 if s in ('未知','UNKNOWN',''):return 'PRICE_STAGE_UNKNOWN'
 if '参考' in s:return 'REFERENCE_ONLY_PRICE'
 if '客户' in s:return 'CUSTOMER_QUOTE_NOT_AWARD'
 if any(k in s for k in ('甲供','乙供')):return 'SUPPLY_METHOD_COLUMN_NOT_CONTRACT_AWARD'
 return 'NAMED_VENDOR_OR_OTHER_PRICE_SCOPE_UNAWARDED'
def run():
 c=sqlite3.connect(DB);c.row_factory=sqlite3.Row
 target={(r['source_sha256'],r['page']) for r in c.execute(
  "SELECT source_sha256,page FROM v39_visual_adjusted_critical_actions WHERE final_action='MULTI_PRICE_COLUMNS_SEMANTIC_OR_SCOPE_UNRESOLVED'")}
 assert len(target)==81
 paths={r['source_sha256']:r['source_file'] for r in c.execute('SELECT source_sha256,source_file FROM record_quality')}
 columns={r['draft_id']:dict(r) for r in c.execute('SELECT * FROM v34_price_column_semantic_evidence')}
 c.executescript("""CREATE TABLE IF NOT EXISTS v42_native_comparative_column_roles(
 draft_id TEXT PRIMARY KEY,source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
 printed_context TEXT NOT NULL,field_price_column_idx INTEGER,
 printed_context_found_in_native_pdf INTEGER NOT NULL,
 source_column_role TEXT NOT NULL,
 saved_numeric_header_role TEXT NOT NULL,
 correct_contract_award_price_proven INTEGER NOT NULL CHECK(correct_contract_award_price_proven=0),
 business_stage_human_verified INTEGER NOT NULL CHECK(business_stage_human_verified=0));
 CREATE INDEX IF NOT EXISTS idx_v42_semantic_group ON v42_native_comparative_column_roles(source_sha256,page,source_column_role);""")
 data=defaultdict(list)
 for r in c.execute('SELECT draft_id,source_sha256,page,evidence_json FROM observations'):
  if (r['source_sha256'],r['page']) in target:
   data[(r['source_sha256'],r['page'])].append(dict(r))
 count=Counter();pages=Counter();new=0
 c.execute('BEGIN IMMEDIATE')
 for (sha,page),entries in sorted(data.items()):
  with pymupdf.open(paths[sha]) as doc:text=doc[page-1].get_text('text')
  if not text.strip():raise RuntimeError('Non-native V42 page unexpectedly found')
  roles=set()
  for e in entries:
   eid=e['draft_id'];original=json.loads(e['evidence_json']);context=str(original.get('context') or 'UNKNOWN')
   binding=original.get('column_binding') or {};header=columns.get(eid,{})
   ci=binding.get('unit_price');role=context_type(context)
   if header.get('semantic_route')=='NONPRICE_OR_PARTIAL_COLUMN_UNFIT_FOR_APPROVED_PRICE':
    role='PARTIAL_OR_NONPRICE_COLUMN_NEEDS_COORDINATE_RECHECK'
   found=int(context.strip() not in ('UNKNOWN','') and context.strip() in text)
   if not found and role!='PARTIAL_OR_NONPRICE_COLUMN_NEEDS_COORDINATE_RECHECK':
    role='CONTEXT_MISSING_IN_NATIVE_SOURCE_TEXT'
   row=(eid,sha,page,context,int(ci) if isinstance(ci,int) else None,found,
        role,header.get('semantic_route','NO_V22_HEADER_BINDING'),0,0)
   old=c.execute('SELECT * FROM v42_native_comparative_column_roles WHERE draft_id=?',(eid,)).fetchone()
   if old:
    if tuple(old)!=row:raise RuntimeError('Frozen source-column role changed')
   else:c.execute('INSERT INTO v42_native_comparative_column_roles VALUES('+','.join('?' for _ in row)+')',row);new+=1
   count[role]+=1;roles.add(role)
  pages[tuple(sorted(roles))]+=1
 c.commit()
 assert sum(count.values())==1482
 assert len(data)==81
 report={'utc':datetime.now(timezone.utc).isoformat(),'pages_evaluated':81,'rows_evaluated':sum(count.values()),'new_row_roles':new,
  'source_column_semantic_counts':dict(count),
  'pages_with_submitted_and_audit_determined_columns':sum(1 for k,v in pages.items() if 'SUBMITTED_FOR_AUDIT_PRICE_COLUMN' in k and 'AUDIT_DETERMINED_PRICE_COLUMN_NOT_CONTRACT_AWARD' in k for _ in range(v)),
  'price_stage_award_or_contract_confirmation':0,
  'interpretation':'Source-native page and source column context rechecked; review-determined audit amounts are not proven signed contract prices.'}
 (DB.parent/'V42-NATIVE-81-PAGE-COMPARATIVE-COLUMN-ROLES.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));c.close()
if __name__=='__main__':run()

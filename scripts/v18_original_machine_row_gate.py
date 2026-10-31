"""V18 read-only 9,976 machine-detail completeness and arithmetic gate, isolated machine staging."""
from __future__ import annotations
import json,csv,sqlite3,hashlib
from pathlib import Path
from collections import Counter
from decimal import Decimal,InvalidOperation
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
DB=BASE/'machine-drafts.sqlite3'
OUT=BASE/'v16-full-source-acceptance/v18-original-machine-row-gate';OUT.mkdir(parents=True,exist_ok=True)
def dec(s):
 try:return Decimal(str(s).replace(',','').replace('￥','').replace('¥','').strip())
 except (InvalidOperation,ValueError):return None
def audit(row):
 did,sha,sid,page,name,feature,unit,q,p,a,evidence=row
 flags=[]
 try:ev=json.loads(evidence or '{}')
 except Exception:ev={};flags.append('INVALID_EVIDENCE_JSON')
 if not name or '\ufffd' in str(name):flags.append('NAME_MISSING_OR_CORRUPT')
 if not unit or '\ufffd' in str(unit):flags.append('UNIT_MISSING_OR_CORRUPT')
 if any(dec(x) is None for x in (q,p,a)):flags.append('NUMERIC_MISSING_OR_UNPARSEABLE')
 else:
  bound=max(Decimal('0.02'),abs(dec(q))*Decimal('0.01')+Decimal('0.015'))
  if abs(dec(q)*dec(p)-dec(a))>bound:flags.append('AMOUNT_ARITHMETIC_MISMATCH')
 if not ev.get('row_bbox'):flags.append('NO_ROW_BBOX')
 if not ev.get('column_binding'):flags.append('NO_COLUMN_BINDING')
 if ev.get('visual_verified') is not True:flags.append('SOURCE_VISUAL_NOT_VERIFIED')
 if ev.get('field_binding_verified') is not True:flags.append('FIELD_BINDING_NOT_VERIFIED')
 if ev.get('record_type') not in ('PRICE_DETAIL',):flags.append('SPECIAL_PRICE_STRUCTURE_NEEDS_TYPE_SPECIFIC_RULES')
 return flags,ev
def main():
 src=sqlite3.connect(f'file:{DB.resolve().as_posix()}?mode=ro',uri=True)
 docs={r[0]:(r[1],r[2]) for r in src.execute('SELECT sha,source_path,page_count FROM source_documents')}
 rows=[];counts=Counter();missing=Counter()
 for row in src.execute('SELECT draft_id,source_sha256,source_id,page_number,item_name,project_feature,unit,quantity,unit_price,amount,evidence_json FROM machine_row_drafts'):
  did,sha,sid,page,name,feature,unit,q,p,a,ej=row
  flags,ev=audit(row)
  doc=docs.get(sha)
  if not doc:flags.append('SOURCE_DOCUMENT_MISSING_FROM_INDEX')
  elif int(page)<1 or int(page)>int(doc[1]):flags.append('SOURCE_PAGE_OUT_OF_RANGE')
  # Only check presence here: the original 1349-SHA audit is a separate frozen artifact.
  detail_flags=[x for x in flags if x not in ('SOURCE_VISUAL_NOT_VERIFIED','FIELD_BINDING_NOT_VERIFIED','SPECIAL_PRICE_STRUCTURE_NEEDS_TYPE_SPECIFIC_RULES')]
  if 'SPECIAL_PRICE_STRUCTURE_NEEDS_TYPE_SPECIFIC_RULES' in flags:category='SPECIAL_PRICING_STRUCTURE_ISOLATED_REQUIRES_DEDICATED_PARSER'
  else:category=('MACHINE_FIELDS_COMPLETE_SOURCE_TRUTH_PENDING' if not detail_flags else 'MACHINE_DETAIL_REPAIR_REQUIRED')
  counts[category]+=1;missing.update(flags)
  rows.append(dict(draft_id=did,source_sha256=sha,source_id=sid,page=page,item_name=name or '',
    specification=feature or '',unit=unit or '',quantity=q or '',unit_price=p or '',amount=a or '',
    pdf_path=doc[0] if doc else '',page_bbox=json.dumps(ev.get('row_bbox'),ensure_ascii=False),
    header_cells=json.dumps(ev.get('header_cells'),ensure_ascii=False),column_binding=json.dumps(ev.get('column_binding'),ensure_ascii=False),
    parser_method=ev.get('method',''),parser_type=ev.get('source_type',''),
    machine_status=category,blocking_flags=';'.join(flags),source_truth_verified=False,
    official_approval='NOT_APPROVED',formal_publishable=0))
 src.close()
 assert len(rows)==9976,('Frozen 9976 count changed',len(rows))
 keys=set()
 for r in rows:
  if r['draft_id'] in keys:raise ValueError('duplicate ID')
  keys.add(r['draft_id'])
 fields=list(rows[0])
 def save(name,items):
  with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
   writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(items)
 save('V18-9976-MACHINE-ROW-QUALITY-REGISTER.csv',rows)
 save('V18-MACHINE-FIELDS-COMPLETE-NOT-APPROVED.csv',[r for r in rows if r['machine_status']=='MACHINE_FIELDS_COMPLETE_SOURCE_TRUTH_PENDING'])
 save('V18-MACHINE-DETAIL-REPAIR-QUEUE.csv',[r for r in rows if r['machine_status']=='MACHINE_DETAIL_REPAIR_REQUIRED'])
 save('V18-SPECIAL-PRICE-STRUCTURES-QUARANTINED.csv',[r for r in rows if r['machine_status']=='SPECIAL_PRICING_STRUCTURE_ISOLATED_REQUIRES_DEDICATED_PARSER'])
 summary=dict(as_of=datetime.now(timezone.utc).isoformat(),input_machine_rows=len(rows),
   machine_field_gate=dict(counts),flags=dict(missing),source_truth_confirmed=0,
   price_publications=0,original_machine_database_unchanged=True,official_registry_unchanged=True)
 (OUT/'V18-MACHINE-DETAIL-GATE-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

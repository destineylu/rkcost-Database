"""V20 classify 837 ordinary-price exceptions using frozen native cells/OCR roles, no OCR rerun."""
import csv,json,sqlite3,collections,re
from decimal import Decimal,InvalidOperation
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V16=BASE/'v16-full-source-acceptance'
OUT=V16/'v20-ordinary-row-exception-audit';OUT.mkdir(parents=True,exist_ok=True)
def dec(x):
 try:return Decimal(str(x).replace(',','').replace('¥','').replace('￥','').strip())
 except (ValueError,InvalidOperation,TypeError):return None
def read(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def main():
 ex=read(V16/'v18-original-machine-row-gate/V18-MACHINE-DETAIL-REPAIR-QUEUE.csv')
 token={x['draft_id']:x for x in read(V16/'v19-existing-machine-row-token-audit/V19-9976-MACHINE-ROW-TOKEN-EVIDENCE.csv')}
 unresolved=[x for x in ex if token[x['draft_id']]['status']!='OCR_ROLE_GEOMETRY_CORROBORATES_MACHINE_FIELDS_NOT_SOURCE_TRUTH']
 assert len(unresolved)==837
 db=sqlite3.connect(f'file:{(BASE/"machine-drafts.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 evidence={x[0]:x[1] for x in db.execute('SELECT draft_id,evidence_json FROM machine_row_drafts') if x[0] in {r['draft_id'] for r in unresolved}}
 out=[];counts=collections.Counter()
 for r in unresolved:
  did=r['draft_id'];ev=json.loads(evidence.get(did) or '{}');typ=ev.get('source_type')
  t=token[did]['status']
  q,p,a=(dec(r[k]) for k in ('quantity','unit_price','amount'))
  flags=[];proposal={};basis={}
  if typ=='NATIVE':
   cells=ev.get('cells') or [];binding=ev.get('column_binding') or {}
   if cells and binding:
    for field in ['item_name','unit','quantity','unit_price','amount']:
     col=binding.get(field)
     if isinstance(col,int) and 0<=col<len(cells):basis[field]=str(cells[col])
   if q is None or p is None or a is None:
    if any(z in str(r['amount']).lower() for z in ['client','业主','甲方','免费','赠送','-', '不计价']):cls='NATIVE_NONNUMERIC_CONTRACTUAL_OR_BUNDLED_LINE'
    else:cls='NATIVE_PRICE_FIELD_UNPARSEABLE_REQUIRES_SOURCE_IMAGE'
   elif 'UNIT_MISSING_OR_CORRUPT' in r['blocking_flags']:cls='NATIVE_UNIT_MISSING_REQUIRES_ROW_GEOMETRY'
   elif a is not None and abs(q*p-a)>max(Decimal('0.02'),abs(q)*Decimal('0.01')+Decimal('0.015')):cls='NATIVE_AMOUNT_MISMATCH_REQUIRES_SOURCE_IMAGE'
   else:cls='NATIVE_LAYOUT_MISMATCH_REQUIRES_SOURCE_IMAGE'
  elif t=='OCR_ROLE_MATCH_BUT_ARITHMETIC_CONFLICT':cls='OCR_ARITHMETIC_CONFLICT'
  elif t=='INCOMPLETE_NUMERIC_FIELDS':cls='OCR_NUMERIC_VALUE_INCOMPLETE'
  elif t=='OCR_COLUMN_HEADER_ROLE_INCOMPLETE':cls='OCR_TABLE_HEADER_ROLE_INCOMPLETE'
  elif t=='OCR_NUMERIC_COLUMN_MATCH_AMBIGUOUS':cls='OCR_NUMERIC_COLUMN_AMBIGUOUS'
  elif t=='OCR_NUMERIC_COLUMNS_MATCHED_NAME_OR_UNIT_NEEDS_RECHECK':cls='OCR_NAME_UNIT_BINDING_AMBIGUOUS'
  else:cls='OTHER_ORIGINAL_PRICE_EXCEPTION'
  # Source-native cell equality can identify a malformed value but never invent a corrected value.
  for field in ('quantity','unit_price','amount'):
   orig=dec(r[field]);bound=dec(basis.get(field))
   if orig is None and bound is not None:proposal[field]=str(bound)
  status='SOURCE_ORIGINAL_ROWS_REQUIRE_INDEPENDENT_CORROBORATION'
  if cls=='NATIVE_NONNUMERIC_CONTRACTUAL_OR_BUNDLED_LINE':status='CANNOT_FORCE_NUMERIC_PRICE'
  counts[cls]+=1
  out.append(dict(draft_id=did,source_id=r['source_id'],page=r['page'],source_sha256=r['source_sha256'],
    classification=cls,status=status,item_name=r['item_name'],unit=r['unit'],quantity=r['quantity'],
    unit_price=r['unit_price'],amount=r['amount'],source_cells=json.dumps(basis,ensure_ascii=False),
    proposed_field_values=json.dumps(proposal,ensure_ascii=False),token_validation=t,
    source_truth_confirmed=False,can_publish=False))
 db.close()
 with (OUT/'V20-837-ORDINARY-PRICE-EXCEPTION-QUEUE.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
 res=dict(utc=datetime.now(timezone.utc).isoformat(),classified=len(out),classifications=dict(counts),
   numerical_forcing_prohibited=True,source_truth_confirmed=0,formal_price_publications=0)
 (OUT/'V20-ORDINARY-EXCEPTION-SUMMARY.json').write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(res,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

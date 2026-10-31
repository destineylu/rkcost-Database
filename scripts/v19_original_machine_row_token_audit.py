"""V19 isolate machine OCR row-token evidence and reconstruct missing column binding as hypothesis."""
from __future__ import annotations
import csv,json,sqlite3,re,collections
from pathlib import Path
from decimal import Decimal,InvalidOperation
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V16=BASE/'v16-full-source-acceptance'
OUT=V16/'v19-existing-machine-row-token-audit';OUT.mkdir(parents=True,exist_ok=True)
DB=BASE/'machine-drafts.sqlite3'
def dec(s):
 try:
  d=Decimal(str(s).replace(',','').replace('￥','').replace('¥','').strip())
  return d if d.is_finite() else None
 except (ValueError,InvalidOperation):return None
def canon(s):return re.sub(r'[\W_]+','',str(s or '')).lower()
def recheck(ident,sid,sha,page,name,unit,q,p,a,ej):
 try:e=json.loads(ej or '{}')
 except Exception:return dict(status='INVALID_EVIDENCE_JSON',fields={},reason='invalid json')
 hdr=e.get('column_headers') or []
 tokens=e.get('row_tokens') or []
 if not isinstance(hdr,list) or not isinstance(tokens,list) or not hdr or not tokens:
  return dict(status='NO_SAVED_OCR_ROW_TOKENS',fields={},reason='missing OCR token/column structure')
 centers={x.get('role'):float(x['center_x']) for x in hdr if isinstance(x,dict) and x.get('role') and x.get('center_x') is not None}
 for role in ('item_name','unit','quantity','unit_price','amount'):
  if role not in centers:return dict(status='OCR_COLUMN_HEADER_ROLE_INCOMPLETE',fields=centers,reason='required heading absent')
 positions=sorted(centers.items(),key=lambda x:x[1])
 boundaries={}
 for i,(role,x) in enumerate(positions):
  lo=(positions[i-1][1]+x)/2 if i else float('-inf')
  hi=(positions[i+1][1]+x)/2 if i<len(positions)-1 else float('inf')
  boundaries[role]=(lo,hi)
 matched={};errors=[]
 expected={'quantity':dec(q),'unit_price':dec(p),'amount':dec(a)}
 if any(x is None for x in expected.values()):return dict(status='INCOMPLETE_NUMERIC_FIELDS',fields={},reason='numeric fields not present')
 for role,val in expected.items():
  candidates=[]
  for t in tokens:
   if not isinstance(t,dict) or not isinstance(t.get('bbox'),list) or len(t['bbox'])!=4:continue
   if dec(t.get('text'))!=val:continue
   b=t['bbox'];cx=(float(b[0])+float(b[2]))/2
   if boundaries[role][0]<=cx<boundaries[role][1] and t.get('bound_role') in (None,role):
    candidates.append(t)
  if len(candidates)!=1:errors.append(f'{role}_OCR_MATCH_COUNT_{len(candidates)}')
  else:matched[role]=candidates[0]
 if errors:return dict(status='OCR_NUMERIC_COLUMN_MATCH_AMBIGUOUS',fields=matched,reason=';'.join(errors))
 # Name/unit require a saved token and matching role; do not silently synthesize fields.
 def textmatches(role,field):
  norm=canon(field)
  if not norm:return []
  return [t for t in tokens if t.get('bound_role')==role and
    (canon(t.get('text'))==norm or (len(norm)>=4 and canon(t.get('text')) in norm and len(canon(t.get('text')))>3))]
 names=textmatches('item_name',name);units=textmatches('unit',unit)
 if not names or not units:
  return dict(status='OCR_NUMERIC_COLUMNS_MATCHED_NAME_OR_UNIT_NEEDS_RECHECK',
    fields=matched,reason='name:'+str(len(names))+' unit:'+str(len(units)))
 matched['item_name']=names[0];matched['unit']=units[0]
 arithmetic=abs(expected['quantity']*expected['unit_price']-expected['amount'])
 tolerance=max(Decimal('0.02'),abs(expected['quantity'])*Decimal('0.01')+Decimal('0.015'))
 if arithmetic>tolerance:return dict(status='OCR_ROLE_MATCH_BUT_ARITHMETIC_CONFLICT',fields=matched,reason=f'difference {arithmetic} tolerance {tolerance}')
 return dict(status='OCR_ROLE_GEOMETRY_CORROBORATES_MACHINE_FIELDS_NOT_SOURCE_TRUTH',fields=matched,reason='')
def main():
 db=sqlite3.connect(f'file:{DB.resolve().as_posix()}?mode=ro',uri=True)
 results=[];counts=collections.Counter()
 for did,sha,sid,page,name,unit,q,p,a,evidence in db.execute('SELECT draft_id,source_sha256,source_id,page_number,item_name,unit,quantity,unit_price,amount,evidence_json FROM machine_row_drafts'):
  ret=recheck(did,sid,sha,page,name,unit,q,p,a,evidence)
  counts[ret['status']]+=1
  results.append(dict(draft_id=did,source_id=sid,page=page,source_sha256=sha,item_name=name,unit=unit,quantity=q,unit_price=p,amount=a,
    status=ret['status'],reason=ret['reason'],matched_ocr_cells=json.dumps(ret['fields'],ensure_ascii=False),
    source_truth_verified=False,registry_publishable=False))
 db.close()
 assert len(results)==9976
 out=OUT/'V19-9976-MACHINE-ROW-TOKEN-EVIDENCE.csv'
 with out.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
 summary=dict(utc=datetime.now(timezone.utc).isoformat(),checked=len(results),outcomes=dict(counts),
    source_truth_verified=0,approved=0,original_machine_db_unchanged=True,original_registry_unchanged=True,
    interpretation='OCR token geometry is an independent binding consistency check, not source truth or approval.')
 (OUT/'V19-ROW-TOKEN-AUDIT-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

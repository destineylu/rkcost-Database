"""V20 preserve 4532 special-price machine records under their original schemas.

No OCR, no unsafe conversion into ordinary quantity*unit price records.
"""
import csv,json,sqlite3,collections
from pathlib import Path
from decimal import Decimal,InvalidOperation
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V16=BASE/'v16-full-source-acceptance'
OUT=V16/'v20-special-price-structure-gates';OUT.mkdir(parents=True,exist_ok=True)
def dec(s):
 try:
  d=Decimal(str(s).replace(',','').replace('¥','').replace('￥','').strip())
  return d if d.is_finite() else None
 except (InvalidOperation,ValueError,TypeError):return None
def within(x,y):
 return abs(x-y)<=max(Decimal('.03'),abs(x)*Decimal('.01')+Decimal('.02'))
def classify(record,e):
 typ=e.get('record_type') or 'UNKNOWN'
 if typ in ('COMPARATIVE_PRICE','VENDOR_SWITCH_QUOTE'):family='COMPARATIVE_OR_VENDOR'
 elif typ in ('COMPOSITE_PRICE','MULTI_COMPONENT_EQUIPMENT_NO_UNIT','TAX_MIXED_PARTS_QUOTE','SIGNAGE_TWO_RATE_COMPONENTS'):family='MULTI_COMPONENT_PRICE'
 elif typ in ('ANNUAL_SERVICE_PRICE','ANNUAL_MULTIFACTOR_SERVICE_PRICE','ROTATED_15_ROW_ANNUAL_SERVICE_MULTIFACTOR'):family='RECURRING_OR_MULTIPLIER'
 elif typ in ('AMOUNT_ONLY',):family='AMOUNT_ONLY'
 elif typ in ('UNIT_PRICE_ONLY','UNIT_RATE_ONLY'):family='RATE_ONLY'
 elif typ in ('COST_COMPONENT',):family='COST_COMPONENT'
 else:family='OTHER_SPECIAL_PRICE'
 q,p,a=[dec(record[x]) for x in ('quantity','unit_price','amount')]
 cells=e.get('cells') or [];bind=e.get('column_binding') or {}
 frequency=None;meta={}
 if family=='RECURRING_OR_MULTIPLIER':
  j=bind.get('annual_frequency')
  if isinstance(j,int) and 0<=j<len(cells):frequency=dec(cells[j])
  meta['frequency']=str(frequency) if frequency is not None else ''
  meta['annual_multiplier_rule']='requires contract calendar, cannot assume 1'
 if family=='COMPARATIVE_OR_VENDOR':
  meta['all_cells']=cells;meta['column_roles']=e.get('column_roles') or {}
  meta['comparison_columns_need_vendor_binding']=True
 if family=='MULTI_COMPONENT_PRICE':
  meta['price_components']=e.get('price_components') or []
  meta['column_headers']=e.get('column_headers') or []
  meta['no_flatten_to_single_unit_price']=True
 if family=='AMOUNT_ONLY':
  meta['amount_qualifier']=e.get('price_basis') or 'amount_only'
 if family=='RATE_ONLY':meta['amount_absent_may_be_normal']=a is None
 if family=='RECURRING_OR_MULTIPLIER' and all(v is not None for v in (q,p,a,frequency)):
  value=q*p*frequency
  if within(value,a):stage='RECURRING_FORMULA_SUPPORTED_MACHINE_ONLY'
  else:stage='RECURRING_FORMULA_OR_PRICE_VERSION_CONFLICT'
 elif family=='RATE_ONLY' and p is not None and a is None:stage='RATE_ONLY_SEMANTICS_RETAINED'
 elif family=='AMOUNT_ONLY' and a is not None and p is None:stage='AMOUNT_ONLY_SEMANTICS_RETAINED'
 elif family=='COMPARATIVE_OR_VENDOR':stage='COMPARISON_COLUMNS_REQUIRE_DEDICATED_BINDING'
 elif family=='MULTI_COMPONENT_PRICE':stage='COMPONENT_PRICE_STRUCTURE_RETAINED'
 elif family=='COST_COMPONENT':stage='COST_COMPONENT_NOT_A_BID_UNIT_PRICE'
 else:stage='SPECIAL_PRICE_SCOPE_UNRESOLVED'
 return family,stage,meta
def main():
 c=sqlite3.connect(f'file:{(BASE/"machine-drafts.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 groups=collections.Counter();rows=[];rec=collections.Counter()
 for did,sha,sid,page,name,spec,unit,q,p,a,j in c.execute('SELECT draft_id,source_sha256,source_id,page_number,item_name,project_feature,unit,quantity,unit_price,amount,evidence_json FROM machine_row_drafts'):
  try:e=json.loads(j or '{}')
  except: e={}
  if (e.get('record_type') or 'UNKNOWN')=='PRICE_DETAIL':continue
  family,stage,meta=classify(dict(quantity=q,unit_price=p,amount=a),e)
  groups[family]+=1;rec[stage]+=1
  rows.append(dict(draft_id=did,source_id=sid,source_sha256=sha,page=page,record_type=e.get('record_type') or 'UNKNOWN',
    family=family,stage=stage,item_name=name or '',specification=spec or '',unit=unit or '',
    quantity_raw=q or '',unit_price_raw=p or '',amount_raw=a or '',
    source_geometry=json.dumps(e.get('row_bbox'),ensure_ascii=False),
    original_cells=json.dumps(e.get('cells') or e.get('row_tokens') or [],ensure_ascii=False),
    original_binding=json.dumps(e.get('column_binding') or e.get('column_headers') or [],ensure_ascii=False),
    component_schema=json.dumps(meta,ensure_ascii=False),
    normalized_historical_unit_price='',source_truth_verified=False,
    official_publishable=False,approval='NOT_APPROVED'))
 c.close()
 assert len(rows)==4532,len(rows)
 with (OUT/'V20-4532-SPECIAL-PRICE-TYPED-QUEUE.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 summary=dict(utc=datetime.now(timezone.utc).isoformat(),typed_rows=len(rows),families=dict(groups),gate_status=dict(rec),
  recurring_formula_only_proves_arithmetic_not_valid_price=True,source_truth_verified=0,
  price_published=0,official_registry_mutated=False)
 (OUT/'V20-SPECIAL-PRICE-TYPED-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

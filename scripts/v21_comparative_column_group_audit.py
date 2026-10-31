"""V21 special comparative line grouping and independent pricing-column safeguards.
Keeps each quote column; detects duplicate groups without choosing a winner.
"""
import sqlite3,json,csv,re,collections,hashlib
from decimal import Decimal,InvalidOperation
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
OUT=BASE/'v16-full-source-acceptance/v21-comparative-column-groups';OUT.mkdir(parents=True,exist_ok=True)
def d(v):
 try:return Decimal(str(v).replace(',','').replace('￥','').replace('¥','').strip())
 except (InvalidOperation,ValueError,TypeError):return None
def ntext(s):return re.sub(r'\s+','',str(s or ''))
def main():
 conn=sqlite3.connect(f'file:{(BASE/"machine-drafts.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 groups=collections.defaultdict(list)
 for did,sha,sid,page,ri,gi,name,unit,q,p,a,ev in conn.execute('''SELECT draft_id,source_sha256,source_id,page_number,row_index,group_index,item_name,unit,quantity,unit_price,amount,evidence_json FROM machine_row_drafts'''):
  try:j=json.loads(ev or '{}')
  except Exception:continue
  if j.get('record_type') not in ('COMPARATIVE_PRICE','VENDOR_SWITCH_QUOTE'):continue
  table=j.get('table_index',0)
  key=(sha,int(page),str(table),int(ri),ntext(str(j.get('cells') or [])[:400]))
  groups[key].append(dict(draft_id=did,source_id=sid,sha=sha,page=page,row_index=ri,group_index=gi,
   item_name=name or '',unit=unit or '',quantity=q or '',unit_price=p or '',amount=a or '',
   binding=j.get('column_binding') or {},roles=j.get('column_roles') or {},headers=j.get('header_cells') or j.get('column_headers') or [],
   cells=j.get('cells') or [],vendor=j.get('vendor') or ''))
 conn.close()
 summary=collections.Counter();out=[];groupcount=0
 for k,items in groups.items():
  groupcount+=1
  cols=collections.defaultdict(list)
  for x in items:
   b=x['binding'];ix=(b.get('quantity'),b.get('unit_price'),b.get('amount'))
   cols[str(ix)].append(x)
  # Exact row+quantity+price+amount duplicates within one source row can be collapsed only inside the same quoted column.
  seen=set();uniques=[];dups=[]
  for x in sorted(items,key=lambda x:int(x['group_index'])):
   b=x['binding'];combo=(b.get('quantity'),b.get('unit_price'),b.get('amount'),x['quantity'],x['unit_price'],x['amount'])
   if combo in seen:dups.append(x['draft_id'])
   else:seen.add(combo);uniques.append(x)
  prices={(x['unit_price'],x['amount']) for x in uniques if d(x['unit_price']) is not None or d(x['amount']) is not None}
  multiple_distinct_prices=len(prices)>1
  if not uniques:state='EMPTY'
  elif len(prices)==0:state='NO_NUMERIC_QUOTE_IN_ROW'
  elif multiple_distinct_prices:state='MULTIPLE_DISTINCT_QUOTES_NO_WINNER_SELECTED'
  elif len(uniques)>1:state='MULTIPLE_COLUMN_BINDINGS_IDENTICAL_PRICE_NOT_BUSINESS_DUPLICATE'
  else:state='SINGLE_QUOTE_COLUMN_NOT_AWARD_EVIDENCE'
  summary[state]+=1
  sample=items[0]
  out.append(dict(source_id=sample['source_id'],source_sha256=sample['sha'],page=sample['page'],
    original_row_index=sample['row_index'],original_item=sample['item_name'],
    source_group_record_count=len(items),distinct_column_bindings=len(cols),
    quoted_record_ids=';'.join(x['draft_id'] for x in uniques),
    same_column_repeated_ids=';'.join(dups),has_multiple_distinct_quotes=multiple_distinct_prices,
    quotation_cells_json=json.dumps([{key:x[key] for key in ('draft_id','group_index','quantity','unit_price','amount','vendor','binding')} for x in uniques],ensure_ascii=False),
    quote_column_headers=json.dumps(sample['headers'],ensure_ascii=False),
    column_semantic_state=state,awarded_vendor_verified=False,accepted_price_column_verified=False,
    source_business_truth_verified=False,approved=False))
 assert sum(len(x) for x in groups.values())==3587
 with (OUT/'V21-COMPARATIVE-ROW-AND-COLUMN-REGISTER.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
 result=dict(utc=datetime.now(timezone.utc).isoformat(),original_comparative_records=3587,
    source_row_groups=groupcount,group_states=dict(summary),
    selected_award_price_columns=0,source_truth_verified=0,registry_mutated=False,
    cautions='Multiple quote columns and quantity-rate adjustment columns are not interchangeable. No vendor winner is selected.')
 (OUT/'V21-COMPARATIVE-COLUMN-SUMMARY.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

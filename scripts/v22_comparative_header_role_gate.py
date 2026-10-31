"""V22 classify comparative quote column purpose from saved cell headers, do not elect winner."""
import sqlite3,csv,json,re,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V=BASE/'v16-full-source-acceptance';OUT=V/'v22-comparative-header-binding';OUT.mkdir(parents=True,exist_ok=True)
PRICE_WORDS=('单价','报价','价格','综合单价','设备单价','人工单价')
AMOUNT_WORDS=('合价','金额','合计','总价','小计','报价合计')
ADJUST_WORDS=('差额','调整','变更','增减','减项','优惠','折扣')
def flatten_heads(raw):
 if not isinstance(raw,list):return []
 if raw and isinstance(raw[0],list):return [str(z or '') for z in raw[-1]]
 return [str(z.get('text','')) if isinstance(z,dict) else str(z or '') for z in raw]
def norm(x):return re.sub(r'\s+','',str(x or ''))
def infer(label):
 t=norm(label)
 if not t:return 'EMPTY_HEADER'
 if any(w in t for w in ADJUST_WORDS):return 'ADJUSTMENT_OR_VARIANCE_COLUMN'
 if any(w in t for w in PRICE_WORDS):return 'UNIT_PRICE_HEADER_ONLY'
 if any(w in t for w in AMOUNT_WORDS):return 'AMOUNT_HEADER_ONLY'
 if '数量' in t or '工程量' in t or '次数' in t:return 'QUANTITY_OR_FREQUENCY_COLUMN'
 return 'NO_EXPLICIT_PRICE_SEMANTIC'
def main():
 db=sqlite3.connect(f'file:{(BASE/"machine-drafts.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 result=[];counts=collections.Counter();rows=collections.defaultdict(list)
 for did,sha,sid,page,ri,gi,ej in db.execute('SELECT draft_id,source_sha256,source_id,page_number,row_index,group_index,evidence_json FROM machine_row_drafts'):
  try:j=json.loads(ej or '{}')
  except Exception:continue
  if j.get('record_type') not in ('COMPARATIVE_PRICE','VENDOR_SWITCH_QUOTE'):continue
  cells=j.get('cells') or []
  b=j.get('column_binding') or {};headers=flatten_heads(j.get('header_cells') or j.get('column_headers') or [])
  price_ix=b.get('unit_price');amount_ix=b.get('amount')
  ph=headers[price_ix] if isinstance(price_ix,int) and 0<=price_ix<len(headers) else ''
  ah=headers[amount_ix] if isinstance(amount_ix,int) and 0<=amount_ix<len(headers) else ''
  pc=infer(ph);ac=infer(ah)
  if pc=='UNIT_PRICE_HEADER_ONLY' and ac=='AMOUNT_HEADER_ONLY':state='QUOTE_COLUMN_HEADERS_SEMANTICALLY_ALIGNED_NOT_AWARD'
  elif not isinstance(price_ix,int) or not isinstance(amount_ix,int):state='PARTIAL_OR_NONPRICE_BINDING'
  elif pc=='ADJUSTMENT_OR_VARIANCE_COLUMN' or ac=='ADJUSTMENT_OR_VARIANCE_COLUMN':state='ADJUSTMENT_PRICE_COLUMN_NOT_BID_RATE'
  else:state='QUOTE_COLUMN_HEADER_AMBIGUOUS'
  counts[state]+=1
  payload=dict(draft_id=did,source_id=sid,source_sha256=sha,page=page,row_index=ri,group_index=gi,
   price_column_index=price_ix if price_ix is not None else '',amount_column_index=amount_ix if amount_ix is not None else '',
   price_column_header=ph,amount_column_header=ah,price_header_role=pc,amount_header_role=ac,
   classification=state,columns_source_json=json.dumps(b,ensure_ascii=False),
   vendor_identity_in_column_verified=False,awarded_quote_verified=False,source_business_truth_verified=False)
  result.append(payload);rows[(sha,page,ri)].append(payload)
 db.close()
 assert len(result)==3587
 with (OUT/'V22-COMPARATIVE-3587-HEADER-ROLE-EVIDENCE.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(result[0]));w.writeheader();w.writerows(result)
 doc=collections.Counter()
 for group in rows.values():
  if any(x['classification']=='QUOTE_COLUMN_HEADERS_SEMANTICALLY_ALIGNED_NOT_AWARD' for x in group):
   doc['GROUP_HAS_HEADER_ALIGNED_QUOTE_NOT_AWARD']+=1
  else:doc['GROUP_NEEDS_HEADER_SEMANTIC_REVIEW']+=1
 out=dict(utc=datetime.now(timezone.utc).isoformat(),source_quote_records=len(result),source_groups=len(rows),
  role_counts=dict(counts),group_counts=dict(doc),awarded_supplier_rows=0,
  quote_business_truth_verified=0,registry_changed=False)
 (OUT/'V22-QUOTE-COLUMN-BINDING-SUMMARY.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(out,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

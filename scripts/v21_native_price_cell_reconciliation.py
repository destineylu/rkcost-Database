"""V21 conservative machine-side repair suggestions for 514 native text prices.
Never equates numerical arithmetic with source PDF truth; never updates drafts.
"""
import csv,re,json,collections
from decimal import Decimal,InvalidOperation
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
SRC=BASE/'v20-ordinary-row-exception-audit/V20-837-ORDINARY-PRICE-EXCEPTION-QUEUE.csv'
OUT=BASE/'v21-native-price-cell-reconciliation';OUT.mkdir(parents=True,exist_ok=True)
PAT=re.compile(r'(?<![0-9])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![0-9])')
def dec(x):
 try:return Decimal(str(x).replace(',','').replace('￥','').replace('¥','').strip())
 except (InvalidOperation,ValueError,TypeError):return None
def candidates(s):
 return [(m.group(),dec(m.group())) for m in PAT.finditer(str(s or ''))]
def main():
 with SRC.open(encoding='utf-8-sig',newline='') as f:allrows=list(csv.DictReader(f))
 rows=[r for r in allrows if r['classification'].startswith('NATIVE_')]
 assert len(rows)==514
 out=[];summary=collections.Counter()
 for r in rows:
  q,p,a=(dec(r[k]) for k in ['quantity','unit_price','amount'])
  raw=[r['quantity'],r['unit_price'],r['amount']]
  outcode=[];proposals={}
  if all(z is not None for z in (q,p,a)):
   err=abs(q*p-a);tol=max(Decimal('.02'),abs(q)*Decimal('.01')+Decimal('.015'))
   outcode.append('ARITHMETIC_CONSISTENT' if err<=tol else 'AMOUNT_ARITHMETIC_MISMATCH')
  else:
   outcode.append('NONNUMERIC_OR_MISSING_FIELDS')
   # Suggest only when exactly one number appears in a text cell, other two values are numeric,
   # and relation holds. A suggestion does NOT authorize changing contractual text fields.
   for index,field in enumerate(('quantity','unit_price','amount')):
    if dec(raw[index]) is not None:continue
    vals=candidates(raw[index])
    if len(vals)!=1 or vals[0][1] is None:continue
    trial=[q,p,a];trial[index]=vals[0][1]
    if all(z is not None for z in trial):
     diff=abs(trial[0]*trial[1]-trial[2]);tol=max(Decimal('.02'),abs(trial[0])*Decimal('.01')+Decimal('.015'))
     if diff<=tol:proposals[field]=str(vals[0][1])
  if r['classification']=='NATIVE_NONNUMERIC_CONTRACTUAL_OR_BUNDLED_LINE':state='CONTRACTUAL_TEXT_PRICE_NOT_NUMERIC_DO_NOT_COERCE';proposals={}
  elif len(proposals)==1:state='SINGLE_NUMBER_WITH_ARITHMETIC_CORROBORATION_NOT_SOURCE_TRUTH'
  elif q is not None and p is not None and a is not None and 'ARITHMETIC_CONSISTENT' in outcode and 'UNIT_MISSING_OR_CORRUPT' in r.get('classification',''):
   state='UNIT_NEEDS_SOURCE_EVIDENCE'
  elif 'ARITHMETIC_CONSISTENT' in outcode:state='NUMERIC_CONSISTENT_OTHER_BINDING_PENDING'
  else:state='ORIGINAL_PDF_IMAGE_OR_CONTRACT_EXPLANATION_REQUIRED'
  summary[state]+=1
  out.append(dict(draft_id=r['draft_id'],source_id=r['source_id'],page=r['page'],
    item_name=r['item_name'],quantity_raw=raw[0],unit_price_raw=raw[1],amount_raw=raw[2],
    native_original_cells=r['source_cells'],alternative_numeric_tokens=json.dumps({f:[str(v) for _,v in candidates(r[f])] for f in ('quantity','unit_price','amount')},ensure_ascii=False),
    correction_proposal=json.dumps(proposals,ensure_ascii=False),classification=state,
    source_truth_verified=False,approved=False))
 with (OUT/'V21-514-NATIVE-SOURCE-CELL-CHECK.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
 res=dict(utc=datetime.now(timezone.utc).isoformat(),native_exceptions=len(rows),states=dict(summary),
   source_truth_verified=0,approved=0,registry_unchanged=True)
 (OUT/'V21-NATIVE-CELL-CHECK-SUMMARY.json').write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(res,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

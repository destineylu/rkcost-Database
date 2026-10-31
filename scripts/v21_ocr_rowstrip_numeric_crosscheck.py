"""V21 323 OCR row-strip independent numeric token comparison with strict ambiguity rejection."""
import sqlite3,csv,json,collections,re
from pathlib import Path
from decimal import Decimal,InvalidOperation
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
B=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
OUT=B/'v21-ocr-exception-gpu-rowstrips'
DB=OUT/'v21-targeted-gpu-row-checkpoints.sqlite3'
def numeric(s):
 s=str(s or '').replace('¥','').replace('￥','').replace(',','').strip()
 if not re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)',s):return None
 try: return Decimal(s)
 except InvalidOperation:return None
def load(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return {r['draft_id']:r for r in csv.DictReader(f)}
def run():
 source=load(B/'v20-ordinary-row-exception-audit/V20-837-ORDINARY-PRICE-EXCEPTION-QUEUE.csv')
 db=sqlite3.connect(f'file:{DB.resolve().as_posix()}?mode=ro',uri=True)
 items=db.execute('SELECT draft_id,source_id,page,status,regions FROM records').fetchall()
 assert len(items)==323
 result=[];counts=collections.Counter()
 for did,sid,page,status,recjson in items:
  r=source[did];pred=json.loads(recjson);numbers=[]
  for x in pred:
   n=numeric(x.get('text'))
   if n is not None and float(x.get('score') or 0)>=.93:
    numbers.append(dict(value=str(n),box=x['row_image_box'],score=x['score']))
  values=collections.Counter(x['value'] for x in numbers)
  expected={k:numeric(r[k]) for k in ('quantity','unit_price','amount')}
  present={k:(str(v) in values if v is not None else False) for k,v in expected.items()}
  missing=[k for k,v in expected.items() if v is None]
  # A token on a strip may belong to an adjacent row: agreement alone is not authoritative.
  corrections={};category='GPU_ROW_STRIP_EVIDENCE_AMBIGUOUS'
  if len(missing)==0 and all(present.values()):
   category='EXISTING_NUMERIC_VALUES_VISIBLE_IN_ROW_STRIP_NOT_SOURCE_TRUTH'
  elif len(missing)==1 and len(numbers)>=2:
   # One arithmetic-derived candidate; *never auto correct* if more than one candidate from neighboring rows.
   k=missing[0];q,p,a=(expected[n] for n in ('quantity','unit_price','amount'))
   if k=='amount' and q is not None and p is not None:computed=q*p
   elif k=='unit_price' and q is not None and a is not None and q!=0:computed=a/q
   elif k=='quantity' and p is not None and a is not None and p!=0:computed=a/p
   else:computed=None
   if computed is not None:
    choices={x['value'] for x in numbers if abs(Decimal(x['value'])-computed)<=max(Decimal('.03'),abs(computed)*Decimal('.0001'))}
    if len(choices)==1:
     corrections[k]=next(iter(choices));category='GPU_ARITHMETIC_SUPPORTED_CORRECTION_HYPOTHESIS_NOT_SOURCE_TRUTH'
  if not numbers:category='GPU_ROW_STRIP_NO_CLEAN_NUMERIC_TOKENS'
  counts[category]+=1
  result.append(dict(draft_id=did,source_id=sid,page=page,old_quantity=r['quantity'],
    old_unit_price=r['unit_price'],old_amount=r['amount'],visible_old_fields=json.dumps(present),
    parsed_numeric_regions=json.dumps(numbers,ensure_ascii=False),correction_hypothesis=json.dumps(corrections),
    state=category,source_truth_verified=False,approved=False))
 db.close()
 path=OUT/'V21-323-GPU-NUMERIC-CROSSCHECK.csv'
 with path.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(result[0]));w.writeheader();w.writerows(result)
 summary=dict(utc=datetime.now(timezone.utc).isoformat(),processed=len(result),classes=dict(counts),
  confirmed_price=0,corrections_committed=0,registry_mutated=False,
  caveat='Strip detection may include adjacent rows; numeric value visibility is not row-field truth.')
 (OUT/'V21-NUMERIC-CROSSCHECK-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':run()

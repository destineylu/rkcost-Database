"""V4 strict merged/bilingual Excel amount-column adapter for classified 371 files.

Requires four independent quantity × rate ↔ amount checks on the same sheet
segment, with >=90% arithmetic agreement before any row is inserted.
Original headers, source hashes and physical Excel row coords are retained.
"""
import os,sys,json,csv,re,argparse,hashlib
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.db import transaction
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,ExcelPriceIntake,PricePublication
from scripts.ingest_native_reorganized_excel import iter_workbook,SOURCE_ROOT,sha_file,text,number,row_building,safe_name,find_header
from scripts.extend_native_reorganized_excel_v2 import better_header
from scripts.classify_371_native_excel_layouts import conservative_header,merge_header,COMPONENT_SHEET
DATA=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
REPORT=DATA/'371-layout-classification.json'
ROUND=Decimal('.01')
def money(q,r):return (q*r).quantize(ROUND,rounding=ROUND_HALF_UP)
def eval_record(idx,vals,cols,amount_idx,sheet,heading,building):
 def v(key):
  ci=cols.get(key)
  return text(vals[ci]) if ci is not None and ci<len(vals) else ''
 name=v('name').strip()
 if not safe_name(name) or re.search(r'(subtotal|grand.?total|amount carried|brought forward|section total|总计|合计|小计|税额|规费)',name,re.I):return None
 unit=v('unit').strip()
 if not unit or len(unit)>60 or unit in ('金额','元','价'):return None
 q=number(v('quantity'));rate=number(v('rate'))
 if q is None or rate is None or q<=0 or rate<0:return None
 raw=(text(vals[amount_idx]) if len(vals)>amount_idx else '').strip()
 amt=number(raw)
 if amt is None or amt<0:return None
 diff=abs(money(q,rate)-amt.quantize(ROUND,rounding=ROUND_HALF_UP))
 return {'worksheet':sheet,'row':idx,'name':name,'unit':unit,'quantity_raw':v('quantity'),
         'unit_price_raw':v('rate'),'amount_raw':raw,'specification':v('spec'),
         'sequence':v('sequence'),'building':building,'header':heading,
         'rate_col':cols['rate']+1,'qty_col':cols['quantity']+1,'amount_col':amount_idx+1,
         'source_cols':{k:c+1 for k,c in cols.items()},'diff':diff}
def parse_sheet(sheet,rawrows,initial_building="UNKNOWN"):
 # Stream only the first 35000 rows, keep segments bounded by repeated headers.
 segments=[];active=None;prior=None;building=initial_building
 def flush():
  if active and active['data']:segments.append(active)
 for idx,tuple_ in rawrows:
  vals=tuple(tuple_[:85])
  if not any(v is not None and text(v).strip() for v in vals):continue
  block=row_building(vals)
  if block:building=block
  one=find_header(vals) or better_header(vals) or conservative_header(vals)
  combined=None
  if prior and idx-prior[0]<=2:
   combined=conservative_header(merge_header(prior[1],vals))
  cols=one or combined
  if cols and all(k in cols for k in ('name','unit','quantity','rate','amount')):
   flush()
   active={'head_row':idx,'cols':cols,'data':[],'building':building}
   prior=(idx,vals);continue
  if active:
   active['data'].append((idx,vals,building))
   if len(active['data'])>35000:break
  prior=(idx,vals)
 flush()
 return segments
def process(source,old_positions,occupied,commit=False):
 path=SOURCE_ROOT/source.relative_path
 if not path.exists() or sha_file(path)!=source.source_sha256:
  return {'state':'CHANGED_OR_MISSING','created':0,'segments':0}
 proposed=[];segments_seen=0;eligible_segments=0;seen_positions=set();examples=[]
 for sheet,iterator,error in iter_workbook(path):
  if error or iterator is None:continue
  if any(k in sheet.lower() for k in COMPONENT_SHEET):continue
  # Keep only likely BOQ source sheets, not roll-ups or price analyses.
  if any(k in sheet.lower() for k in ('summary','汇总表','合同汇总','工程造价汇总')):continue
  initial_building=source.building_hint if source.building_hint in ('A座','B座','C座') else 'UNKNOWN'
  segments=parse_sheet(sheet,iterator,initial_building)
  segments_seen+=len(segments)
  for segment in segments:
   cols=segment['cols']
   current=cols['amount']
   amount_indices=sorted(set(v for v in [current,current-1,current+1,current-2,current+2] if v>=0 and v not in cols.values()))
   # Except the original explicit amount header itself.
   amount_indices=[current]+amount_indices
   scores=[]
   for amount_idx in amount_indices:
    records=[]
    for row,vals,building in segment['data']:
     rec=eval_record(row,vals,cols,amount_idx,sheet,segment['head_row'],building)
     if rec:records.append(rec)
    if len(records)<4:continue
    matches=[x for x in records if x['diff']<=ROUND]
    if len(matches)<4 or len(matches)/len(records)<0.9:continue
    scores.append((len(matches),len(records),-abs(amount_idx-current),amount_idx,records))
   if not scores:continue
   scores.sort(reverse=True,key=lambda x:x[:3])
   if len(scores)>1 and scores[0][:2]==scores[1][:2]:
    # Conflicting arithmetic interpretations, leave unresolved.
    continue
   good=scores[0]
   eligible_segments+=1
   for row in good[4]:
    if row['diff']>ROUND:continue
    if (source.source_sha256,sheet,row['row']) in old_positions:continue
    if (sheet,row['row']) in occupied or (sheet,row['row']) in seen_positions:continue
    seen_positions.add((sheet,row['row']))
    if len(examples)<6:examples.append({'sheet':sheet,'row':row['row'],'name':row['name'][:90],
       'unit':row['unit'],'quantity':row['quantity_raw'],'unit_price':row['unit_price_raw'],
       'amount':row['amount_raw'],'original_amount_header_column':current+1,
       'verified_amount_column':row['amount_col'],'building':row['building']})
    original=row['source_cols'].copy()
    original['amount_header_column_original']=current+1
    original['amount']=row['amount_col']
    original['header_relocation_rule']='V4_ARITHMETIC_ALIGNED_ADJACENT_COLUMN'
    capture={'name':row['name'],'specification':row['specification'][:1200],
         'unit':row['unit'],'quantity_raw':row['quantity_raw'][:160],
         'unit_price_raw':row['unit_price_raw'][:160],'amount_raw':row['amount_raw'][:160],
         'worksheet':sheet,'row':row['row'],'sequence':row['sequence'][:70],
         'building':row['building'],'header_row':row['header'],'columns':original,
         'rule_id':'V4_SPLIT_HEADER_AND_AMOUNT_COL_VALIDATED'}
    fp=hashlib.sha256(json.dumps(capture,sort_keys=True,ensure_ascii=False).encode('utf8')).hexdigest()
    proposed.append(NativeExcelPriceCandidate(
      source=source,worksheet=sheet,source_row=row['row'],
      original_sequence=row['sequence'][:70],building=row['building'],
      table_header_row=row['header'],item_name=row['name'],
      specification=row['specification'][:1200],unit=row['unit'],
      quantity_raw=row['quantity_raw'][:160],unit_price_raw=row['unit_price_raw'][:160],
      amount_raw=row['amount_raw'][:160],
      recomputed_amount=str(money(number(row['quantity_raw']),number(row['unit_price_raw']))),
      amount_check='MONEY_MATCH',source_columns=original,
      price_stage_candidate=source.document_stage_candidate+'_UNCONFIRMED',
      row_fingerprint=fp,review_state='EXTRACTED_UNREVIEWED'))
 if commit and proposed:
  with transaction.atomic():
   NativeExcelPriceCandidate.objects.bulk_create(proposed,batch_size=150)
 return {'state':'MATCHED_SEGMENTS' if proposed else 'NO_STRICT_MATCH',
         'created':len(proposed),'segments':segments_seen,'matched_segments':eligible_segments,'examples':examples}
def main():
 parser=argparse.ArgumentParser()
 parser.add_argument('--commit',action='store_true')
 args=parser.parse_args()
 rows=json.loads(REPORT.read_text(encoding='utf8'))['findings']
 all_src={str(x.pk):x for x in NativeExcelSource.objects.all()}
 old=set(ExcelPriceIntake.objects.values_list('source_sha256','worksheet','original_row'))
 occupied=defaultdict(set)
 for id_,w,r in NativeExcelPriceCandidate.objects.values_list('source_id','worksheet','source_row'):occupied[id_].add((w,r))
 for id_,w,r in NativeExcelPartialPriceEvidence.objects.values_list('source_id','worksheet','source_row'):occupied[id_].add((w,r))
 formal=PricePublication.objects.count()
 results=[];totals=Counter()
 for i,row in enumerate(rows,1):
  source=all_src[row['source_id']]
  try:
   res=process(source,old,occupied[source.pk],args.commit)
  except Exception as e:res={'state':'ERROR','created':0,'error_type':type(e).__name__,'error_message':str(e)[:260]}
  totals[res['state']]+=1;totals['new_rows']+=res['created']
  results.append({'source':source.relative_path,'previous_category':row['category'],**res})
  if i%80==0:print('V4_PROGRESS',i,totals['new_rows'],dict(totals),flush=True)
 assert PricePublication.objects.count()==formal
 result={'mode':'COMMIT' if args.commit else 'DRY_RUN','source_count':len(rows),
         'status_counts':dict(totals),'source_rows':results,
         'native_complete_total':NativeExcelPriceCandidate.objects.count(),
         'preserved_formal_price_count':PricePublication.objects.count()}
 (DATA/f'371-strict-multiline-v4-{result["mode"].lower()}.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print('V4_RESULT',json.dumps({k:v for k,v in result.items() if k!='source_rows'},ensure_ascii=True))
if __name__=='__main__':main()

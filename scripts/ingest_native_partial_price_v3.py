"""Third-stage SOURCE-ONLY Excel evidence: missing units and rate-only lists.

These are NEVER NativeExcelPriceCandidate records. They cannot be approved,
quoted, or treated as complete BOQ items. No fabricated quantity, unit or amount.
Original bytes remain unchanged. Supports .xls, .xlsx, .xlsm.
"""
import argparse,csv,json,re,sys,os,hashlib
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal,ROUND_HALF_UP
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django
django.setup()
from django.db import transaction
from backend.ingestion.source_paths import local_original
from backend.core.models import (NativeExcelSource,NativeExcelPriceCandidate,
    NativeExcelPartialPriceEvidence,ExcelPriceIntake,PricePublication)
from scripts import ingest_native_reorganized_excel as core
from scripts.extend_native_reorganized_excel_v2 import rank,norm
# Stored source identity; files are read from the project copy through local_original.
ROOT_DATA=Path(r'D:\程序\database\融科\融科2025-2026合同成本')
OUT=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
VERSION='NATIVE_EXCEL_PARTIAL_PRICE_V3_1'
def categorize_rate(label):
 s=norm(label)
 if re.search(r'(上期|前期|历史|往年|上年|去年|previous|prior|lastyear)',s,re.I):
  if re.search(r'(价格|单价|合同价|报价|price)',s,re.I):return 'historical'
 if (rank('rate',label)>=45 or
     any(t in s for t in ('单价优惠后','优惠后单价','报价单价','合同单价','综合单价','除税综合单价'))):
  return 'current'
 return ''
def columns_of_header(vals):
 positions={}
 for k in ('name','spec','unit','quantity','amount'):
  choices=sorted([(rank(k,v),i) for i,v in enumerate(vals[:55])],key=lambda t:(-t[0],t[1]))
  if choices and choices[0][0]>=15:positions[k]=choices[0][1]
 current=[];history=[]
 for i,val in enumerate(vals[:55]):
  kind=categorize_rate(core.text(val))
  if kind=='current':current.append(i)
  if kind=='historical':history.append(i)
 if current:positions['rate']=current[-1]  # prefer later discounted/current column
 if history:positions['historical_rate']=history[-1]
 return positions
def valid_header(vals):
 cols=columns_of_header(vals)
 if 'name' not in cols:return None
 if 'rate' not in cols and 'historical_rate' not in cols:return None
 if 'rate' in cols and any(cols['rate']==cols.get(k) for k in ('name','quantity','amount','unit')):return None
 if 'historical_rate' in cols and any(cols['historical_rate']==cols.get(k) for k in ('name','quantity','amount','unit')):return None
 if len(set(cols.values()))!=len(cols):return None
 if 'unit' not in cols and not {'name','quantity','rate','amount'}.issubset(cols):
  return None
 return cols

def extract(src,occupied,legacy_positions):
 path=local_original(ROOT_DATA/src.relative_path)
 if not path.is_file():return [],{'status':'MISSING_FILE'}
 if core.sha_file(path)!=src.source_sha256:
  return [],{'status':'ORIGINAL_HASH_CHANGED'}
 candidates=[];counts=Counter();headers=0;partial_conflicts=0
 initial=src.building_hint if src.building_hint in ('A座','B座','C座') else 'UNKNOWN'
 for sheet,iterator,error in core.iter_workbook(path):
  if any(t in sheet.lower() for t in ('单价分析','单价组成','组价分析','综合单价分析','费用分析','成本分析','price analysis','rate analysis')):
   counts['COST_COMPONENT_ANALYSIS_SHEET_EXCLUDED']+=1
   continue
  if error:
   counts['SHEET_'+error]+=1;continue
  header=None;building=initial
  for rowno,values in iterator:
   vals=tuple(values)
   if not any(v is not None and core.text(v).strip() for v in vals):continue
   proposed=valid_header(vals)
   if proposed:
    header=(rowno,proposed,tuple(core.text(v) for v in vals))
    headers+=1
    continue
   special=core.row_building(vals)
   if special:
    building=special
    continue
   # A/B/C as a row's first column (not a standalone title)
   marker=core.text(vals[0]) if vals else ''
   if marker.strip() in ('A','B','C','A座','B座','C座') and any(core.text(v).strip() for v in vals[1:]):
    building=marker.strip()[0]+'座'
   if not header:continue
   header_no,cols,raw_headers=header
   def value(role):
    n=cols.get(role)
    return core.text(vals[n]) if n is not None and n<len(vals) else ''
   name=value('name').strip()
   if not core.safe_name(name):continue
   if (src.source_sha256,sheet,rowno) in legacy_positions:
    counts['LEGACY_ALREADY_REGISTERED']+=1;continue
   if (sheet,rowno) in occupied:
    counts['COMPLETE_ROW_ALREADY_REGISTERED']+=1;continue
   q=core.number(value('quantity'))
   amt=core.number(value('amount'))
   rate=core.number(value('rate'))
   previous=core.number(value('historical_rate'))
   unit=value('unit')[:100]
   spec=value('spec')[:1500]
   kind=None;chosen_rate=None;header_name=''
   arithmetic='NOT_APPLICABLE'
   # Missing unit: retain the monetary facts, including verified arithmetic,
   # but NEVER infer the measuring unit from text or material type.
   if 'unit' not in cols and rate is not None and q is not None and amt is not None:
    if q>=0 and rate>=0 and amt>=0:
     comp=(q*rate).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
     if abs(comp-amt.quantize(Decimal('.01'),rounding=ROUND_HALF_UP))<=Decimal('.01'):
      kind='MISSING_MEASUREMENT_UNIT';chosen_rate=rate
      header_name=raw_headers[cols['rate']]
      arithmetic='MATCH_WITHOUT_UNIT'
     else:counts['MISSING_UNIT_AMOUNT_MISMATCH_NOT_INGESTED']+=1
   # Rate-only: a sheet explicitly presents current unit prices, but has no
   # quantity/total columns at all. Missing quantity must remain absent.
   elif ('unit' in cols and 'quantity' not in cols and 'amount' not in cols
         and rate is not None and rate>=0 and unit):
    kind='CURRENT_UNIT_PRICE_ONLY';chosen_rate=rate
    header_name=raw_headers[cols['rate']]
   # Prior-contract rate only: source explicitly labels it historical, while
   # current price is not present. Never misstate it as current price.
   elif ('unit' in cols and previous is not None and previous>=0 and
         rate is None and unit and q is None and amt is None):
    kind='PREVIOUS_CONTRACT_PRICE_REFERENCE';chosen_rate=previous
    header_name=raw_headers[cols['historical_rate']]
   if not kind:continue
   if len(name)>400 or len(unit)>100 or (unit and len(unit)>40):continue
   src_cols={k:v+1 for k,v in cols.items()}
   snapshot={'sheet':sheet,'row':rowno,'building':building,'name':name,
     'spec':spec,'unit':unit,'quantity':value('quantity'),
     'rate':value('historical_rate') if kind=='PREVIOUS_CONTRACT_PRICE_REFERENCE' else value('rate'),
     'amount':value('amount'),'kind':kind,'header_row':header_no,'columns':src_cols}
   fp=hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False).encode('utf8')).hexdigest()
   candidates.append(dict(source=src,worksheet=sheet,source_row=rowno,
     building=building,item_name=name,specification=spec,unit_raw=unit,
     quantity_raw=value('quantity')[:160],
     unit_price_raw=snapshot['rate'][:160],amount_raw=value('amount')[:160],
     evidence_kind=kind,rate_header=header_name[:240],source_columns=src_cols,
     amount_check=arithmetic,row_fingerprint=fp,review_state='INCOMPLETE_REVIEW_ONLY'))
   counts[kind]+=1
 report={'headers_detected':headers,'counts':dict(counts),'status':'READ_ONLY_PARSED',
         'original_hash_verified':True}
 return candidates,report

def main():
 ap=argparse.ArgumentParser()
 ap.add_argument('--commit',action='store_true')
 ap.add_argument('--start',type=int,default=0)
 ap.add_argument('--limit',type=int,default=520)
 args=ap.parse_args()
 sources=list(NativeExcelSource.objects.order_by('relative_path'))
 assert len(sources)==520
 original_pub=PricePublication.objects.count()
 legacy=set(ExcelPriceIntake.objects.values_list('source_sha256','worksheet','original_row'))
 covered={x['source_id'] for x in NativeExcelPriceCandidate.objects.values('source_id').distinct()}
 occupied={}
 for sid,ws,r in NativeExcelPriceCandidate.objects.values_list('source_id','worksheet','source_row'):
  occupied.setdefault(sid,set()).add((ws,r))
 existing={(sid,ws,r,kind):fp for sid,ws,r,kind,fp in NativeExcelPartialPriceEvidence.objects.values_list('source_id','worksheet','source_row','evidence_kind','row_fingerprint')}
 start=max(0,args.start);end=min(520,start+args.limit)
 stats=Counter();output=[]
 for i in range(start,end):
  src=sources[i]
  try:
   rows,report=extract(src,occupied.get(src.pk,set()),legacy)
   to_create=[]
   for row in rows:
    key=(src.pk,row['worksheet'],row['source_row'],row['evidence_kind'])
    if key in existing:
     if existing[key]!=row['row_fingerprint']:
      raise RuntimeError('Previously stored evidence content mapping changed: '+src.relative_path)
     stats['previously_registered_partial_rows']+=1
    else:to_create.append(NativeExcelPartialPriceEvidence(**row))
   if args.commit and to_create:
    with transaction.atomic():
     NativeExcelPartialPriceEvidence.objects.bulk_create(to_create,batch_size=150)
   stats['new_partial_rows']+=len(to_create)
   stats['scanned_sources']+=1
   stats['sources_with_partial_rows']+=bool(to_create)
   for k,v in report.get('counts',{}).items():stats[k]+=v
   record={'source_path':src.relative_path,'stage':src.document_stage_candidate,
           'existing_complete':len(occupied.get(src.pk,set())),
           'found_partial_rows':len(rows),'new_partial_rows':len(to_create),
           'status':report['status'],'details':report}
  except Exception as exc:
   stats['errors']+=1
   record={'source_path':src.relative_path,'status':'PARSER_ERROR',
     'error_type':type(exc).__name__,'error_message':str(exc)[:280]}
  output.append(record)
  if (i-start+1)%80==0:
   print('V3_PROGRESS',i+1,'sources','possible new partial',stats['new_partial_rows'],'errors',stats['errors'],flush=True)
 assert PricePublication.objects.count()==original_pub
 result={'run_utc':datetime.now(timezone.utc).isoformat(),'parser_version':VERSION,
   'mode':'COMMIT' if args.commit else 'DRY_RUN','start':start,'end':end,
   'counts':dict(stats),'total_partial_in_registry':NativeExcelPartialPriceEvidence.objects.count(),
   'rows':output,'orig_files_mutated':False,'formal_price_publications_created':0}
 OUT.mkdir(exist_ok=True,parents=True)
 dest=OUT/f'v3-{"commit" if args.commit else "dryrun"}-{start:04d}-{end:04d}.json'
 dest.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print('V3_RESULT',json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=True))
if __name__=='__main__':main()

"""Incremental, audited, no-OCR extraction of reorganized original Excel cost files.

Use the frozen 520-file inventory, verify every source SHA, parse xlsx/xlsm/xls
read-only; store ONLY confidently located priced detail rows to an unapproved
native-Excel layer. Preserve original ordering and building headings. Skip
original source cells already registered in legacy ExcelPriceIntake.

Usage:
  .venv/Scripts/python.exe scripts/ingest_native_reorganized_excel.py --start 0 --limit 30
  .venv/Scripts/python.exe scripts/ingest_native_reorganized_excel.py --start 30 --limit 60
  .venv/Scripts/python.exe scripts/ingest_native_reorganized_excel.py --all
"""
import argparse,csv,hashlib,json,re,sys,uuid
from collections import Counter,defaultdict
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
from pathlib import Path

# All runtime libraries are pinned in the project virtualenv; no system site-packages fallback.
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django
django.setup()
from django.conf import settings
from django.db import transaction
from backend.ingestion.source_paths import local_original
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,ExcelPriceIntake,PricePublication
from openpyxl import load_workbook
import xlrd

# Stored source identity; files are read from the project copy through local_original.
SOURCE_ROOT=Path(r'D:\程序\database\融科\融科2025-2026合同成本')
INDEX=ROOT/'runtime/registry/reorganized_2025_2026_excel/excel-stage-review-queue.csv'
OUT=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
VERSION='NATIVE_EXCEL_SAFE_TABLE_V1'
NUMERIC_MONEY=Decimal('0.01')
CODE= re.compile(r'^(?:[A-C]座|[A-C]座(?:工程|明细|报价|装修改造))$')
SUMMARY_RE=re.compile(r'(?:总计|合计|小计|总金额|汇总|计税|税金|税额|措施费合计|含税总价|成本总价|暂列金额|规费)')
NAMES=['清单项目名称','项目名称','项目内容','项目','工程名称','工程项目','清单名称','分部分项工程名称','材料名称','设备名称','服务项目','工作内容','服务内容','货物名称','名称','子目名称','费用名称','工程内容','产品名称']
UNITS=['计量单位','单位']
QUANTITIES=['工程数量','工程量','数量','计价数量','合计数量','计量数量','工程量(暂定)','面积','数量/工程量']
RATES=['综合单价','投标单价','含税单价','不含税单价','单价','单价(元)','单价（元）','单价(含税)','单价(元/次)','单位报价','报价单价','综合价格']
AMOUNTS=['合价','合计金额','报价金额','投标总价','金额','合计','总价','小计','总金额','综合合价']
SEQUENCES=['序号','编号','清单序号','项次']
SPECIFICATIONS=['项目特征','项目特征描述','项目规格','规格型号','规格','技术要求','规格特征','项目描述','备注']
TOP_PRICE_STAGES={
 'CONTRACT_ATTACHMENT':'CONTRACT_ATTACHMENT_UNCONFIRMED',
 'SUPPLEMENT':'SUPPLEMENT_UNCONFIRMED','CHANGE':'CHANGE_UNCONFIRMED',
 'SETTLEMENT':'SETTLEMENT_UNCONFIRMED','QUOTATION':'QUOTATION_UNCONFIRMED',
 'BID_SUBMISSION':'BID_SUBMISSION_UNCONFIRMED','BID_COMPARISON':'BID_COMPARISON_UNCONFIRMED',
 'TENDER_BASE':'TENDER_BASE_UNCONFIRMED','BUDGET':'BUDGET_UNCONFIRMED',
 'OTHER':'UNKNOWN'}
def digest(raw):
 return hashlib.sha256(raw).hexdigest()
def sha_file(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for part in iter(lambda:f.read(1024*1024),b''):h.update(part)
 return h.hexdigest()
def text(x):
 if x is None:return ''
 if isinstance(x,bool):return str(int(x))
 if isinstance(x,float):return format(Decimal(str(x)),'f')
 return str(x).strip().replace('\r\n','\n')
def clean_label(s):
 return re.sub(r'[\s\r\n:：,，（）()\[\]【】元人民币\-]+','',text(s)).lower()
def header_column(label,keys):
 s=clean_label(label)
 if not s:return False
 # Reject explanatory summary words, but allow 合计 as an actual amount header.
 return any(s==clean_label(k) or (s.startswith(clean_label(k)) and
                     len(s)<=len(clean_label(k))+6) for k in keys)
def find_header(values):
 v=[text(x)[:120] for x in values[:100]]
 cols={}
 for k,keys in [('name',NAMES),('unit',UNITS),('quantity',QUANTITIES),
                ('rate',RATES),('amount',AMOUNTS),('sequence',SEQUENCES),
                ('spec',SPECIFICATIONS)]:
  for priority in range(2):
   found=None
   for i,a in enumerate(v):
    norm=clean_label(a)
    if (any(norm==clean_label(x) for x in keys) if priority==0 else header_column(a,keys)):
     # Exclude unit price header if looking for measurement unit.
     if k=='unit' and ('单价' in a or '元' in a):continue
     if k=='rate' and ('合价' in a or '总价' in a or '金额' in a):continue
     if k=='amount' and ('单价' in a or '费率' in a):continue
     found=i;break
   if found is not None:
    cols[k]=found;break
 required={'name','unit','quantity','rate','amount'}
 if not required.issubset(cols) or len({cols[k] for k in required})!=5:
  return None
 return cols
def number(raw):
 s=text(raw).strip().replace(',','').replace('，','').replace(' ','').replace('￥','').replace('¥','')
 if not s or s in ('-','—','/','--'):return None
 if s.endswith('%') or '/' in s or re.search('[A-Za-z\u4e00-\u9fff]',s):return None
 try:
  x=Decimal(s)
  if not x.is_finite() or abs(x)>Decimal('1e18'):return None
  return x
 except InvalidOperation:return None
def row_building(vals):
 nonblank=[text(x).strip() for x in vals if text(x).strip()]
 if len(nonblank)<=2:
  for candidate in nonblank:
   c=candidate.replace(' ','')
   if CODE.fullmatch(c):
    return c[0]+'座'
 return None
def safe_name(name):
 name=text(name).strip()
 if not (2<=len(name)<=400):return False
 if SUMMARY_RE.search(name):return False
 if name in ('无','/','金额','单价','工程量','项目','项目名称'):return False
 return True
def iter_workbook(p,limit_rows=35000):
 suffix=p.suffix.lower()
 # Reuse the controlled-source validator before any Excel XML/OLE parsing.
 # Upload size limits alone do not bound ZIP expansion or validate content.
 from backend.ingestion.storage import detect_format,IngestionError
 actual=detect_format(p)
 if not ((suffix in ('.xlsx','.xlsm') and actual in ('.xlsx','.xlsm')) or (suffix=='.xls' and actual=='.xls')):
  raise IngestionError('excel_content_type_mismatch')
 if suffix in ('.xlsx','.xlsm'):
  wb=load_workbook(p,read_only=True,data_only=True,keep_links=False)
  try:
   for ws in wb.worksheets:
    if ws.max_row is not None and ws.max_row>limit_rows*5:
     yield ws.title,None,'EXCESSIVE_DECLARED_SHEET_ROWS'
     continue
    def rows():
     for idx,values in enumerate(ws.iter_rows(values_only=True),1):
      if idx>limit_rows:raise RuntimeError('SHEET_ROW_LIMIT_35000')
      yield idx,values
    try:
     yield ws.title,rows(),None
    except Exception as exc:yield ws.title,None,type(exc).__name__
  finally:wb.close()
 else:
  book=xlrd.open_workbook(str(p),on_demand=True)
  try:
   for ws in book.sheets():
    if ws.nrows>limit_rows:
     yield ws.name,None,'SHEET_ROW_LIMIT_35000'
     continue
    yield ws.name,((i+1,ws.row_values(i)) for i in range(ws.nrows)),None
  finally:book.release_resources()
def parse_file(path,inventory,old_rows):
 rows=[];issues=Counter();by_sheet={};sheet_count=0;old_skips=0;total_arith_fail=0
 stage=TOP_PRICE_STAGES.get(inventory['working_stage'],'UNKNOWN')
 for sheet,stream,err in iter_workbook(path):
  sheet_count+=1
  if err:
   issues['SHEET_'+err]+=1;continue
  header=None;building=None
  if inventory['building_hint'] in ('A座','B座','C座'):building=inventory['building_hint']
  seen_hdr=False;price_count=0
  for idx,vals in stream:
   vals=tuple(vals)
   if not any(x is not None and text(x).strip() for x in vals):continue
   local_header=find_header(vals)
   if local_header:
    header=(idx,local_header)
    seen_hdr=True
    issues['TABLE_HEADER_FOUND']+=1
    continue
   section=row_building(vals)
   if section:
    building=section
    issues['BUILDING_HEADER_FOUND']+=1
    continue
   if header is None:
    continue
   header_no,cols=header
   def cell(k):
    col=cols.get(k)
    return vals[col] if col is not None and col<len(vals) else None
   name=text(cell('name')).strip()
   if not name:
    continue
   if SUMMARY_RE.search(name):
    issues['SUMMARY_OR_SUBTOTAL_EXCLUDED']+=1
    continue
   if not safe_name(name):continue
   q=number(cell('quantity'))
   rate=number(cell('rate'))
   amount=number(cell('amount'))
   unit=text(cell('unit')).strip()
   if q is None or rate is None or amount is None:
    issues['NON_NUMERIC_OR_INCOMPLETE_LINE']+=1
    continue
   if not unit or len(unit)>100 or (re.search(r'[\d]',unit) and len(unit)>8):
    issues['NO_VALID_UNIT']+=1;continue
   if q<0 or rate<0 or amount<0:
    issues['NEGATIVE_PRICE_QUANTITY_REVIEW']+=1;continue
   expected=(q*rate).quantize(NUMERIC_MONEY,rounding=ROUND_HALF_UP)
   difference=abs(expected-amount.quantize(NUMERIC_MONEY,rounding=ROUND_HALF_UP))
   # A mismatch is retained as a candidate with a large warning, never an approved price.
   status='MONEY_MATCH' if difference<=NUMERIC_MONEY else 'MONEY_MISMATCH_REVIEW'
   if status!='MONEY_MATCH':total_arith_fail+=1
   key=(inventory['sha256'],sheet,idx)
   if key in old_rows:
    old_skips+=1
    issues['PRIOR_EXCEL_SOURCE_ROW_ALREADY_REGISTERED']+=1
    continue
   src_cols={k:cols[k]+1 for k in cols}
   evidence={'worksheet':sheet,'row':idx,'original_sequence':text(cell('sequence'))[:65],
       'building':building or 'UNKNOWN','item_name':name,'specification':text(cell('spec'))[:1500],
       'unit':unit,'quantity_raw':text(cell('quantity'))[:150],'unit_price_raw':text(cell('rate'))[:150],
       'amount_raw':text(cell('amount'))[:150],'recomputed_amount':str(expected),
       'amount_check':status,'source_columns':src_cols,'table_header_row':header_no,
       'price_stage_candidate':stage}
   fingerprint=digest(json.dumps(evidence,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8'))
   evidence['row_fingerprint']=fingerprint
   rows.append(evidence)
   price_count+=1
  by_sheet[sheet]={'candidate_rows':price_count,'header_found':seen_hdr}
 findings={'sheets':by_sheet,'issue_counts':dict(issues),
           'amount_mismatch_count':total_arith_fail,
           'legacy_source_rows_skipped':old_skips,
           'scanner_version':VERSION,'source_mutation':False,'source_file_size':path.stat().st_size}
 return rows,sheet_count,old_skips,findings

def ingest_file(inventory,prior,preexisting_count):
 rel=inventory['relative_path']
 path=local_original(SOURCE_ROOT/rel)
 key=digest(rel.replace('/','\\').casefold().encode('utf8'))
 existing=NativeExcelSource.objects.filter(source_key=key).first()
 if existing:
  if existing.source_sha256!=inventory['sha256'] or existing.relative_path!=rel or existing.parser_version!=VERSION:
   raise RuntimeError('SOURCE_HAS_CHANGED_OR_PARSER_VERSION_COLLISION: '+rel)
  return {'state':'ALREADY_REGISTERED','path':rel,'new_rows':0,
      'previously_registered_rows':existing.detected_price_rows,'skipped_legacy':existing.skipped_existing_rows}
 if not path.is_file():
  return {'state':'MISSING_OR_MOVED','path':rel,'new_rows':0,'skipped_legacy':0}
 if sha_file(path)!=inventory['sha256']:
  return {'state':'SOURCE_SHA_MISMATCH','path':rel,'new_rows':0,'skipped_legacy':0}
 try:
  rows,sheet_count,legacy_count,findings=parse_file(path,inventory,prior)
  parsed_state='PARSED_CANDIDATES' if rows else 'NO_SAFE_PRICED_ROWS'
 except Exception as exc:
  rows=[];sheet_count=0;legacy_count=0
  findings={'error_type':type(exc).__name__,'error_message':str(exc)[:400],'source_mutation':False}
  parsed_state='PARSER_ERROR'
 with transaction.atomic():
  src=NativeExcelSource.objects.create(
    source_key=key,relative_path=rel,original_root=str(SOURCE_ROOT),
    source_sha256=inventory['sha256'],size_bytes=int(inventory['size_bytes']),
    document_stage_candidate=inventory['working_stage'],
    project_group_candidate=inventory['project_group'],
    contract_codes_candidate=inventory['contract_codes'],
    business_directory=inventory['business_directory'],
    building_hint=inventory['building_hint'],legacy_sources=inventory['previous_source_ids'],
    duplicated_content_group=inventory['duplicate_hash_group'],
    parser_version=VERSION,parsing_state=parsed_state,parsed_sheet_count=sheet_count,
    detected_price_rows=len(rows),skipped_existing_rows=legacy_count,findings=findings)
  entities=[NativeExcelPriceCandidate(source=src,worksheet=x['worksheet'],
    source_row=x['row'],original_sequence=x['original_sequence'],building=x['building'],
    table_header_row=x['table_header_row'],item_name=x['item_name'],
    specification=x['specification'],unit=x['unit'],
    quantity_raw=x['quantity_raw'],unit_price_raw=x['unit_price_raw'],
    amount_raw=x['amount_raw'],recomputed_amount=x['recomputed_amount'],
    amount_check=x['amount_check'],source_columns=x['source_columns'],
    price_stage_candidate=x['price_stage_candidate'],row_fingerprint=x['row_fingerprint'],
    review_state='EXTRACTED_UNREVIEWED') for x in rows]
  NativeExcelPriceCandidate.objects.bulk_create(entities,batch_size=250)
 return {'state':parsed_state,'path':rel,'new_rows':len(rows),
         'skipped_legacy':legacy_count,'amount_mismatches':findings.get('amount_mismatch_count',0),
         'issue_counts':findings.get('issue_counts',{})}

def main():
 parser=argparse.ArgumentParser()
 parser.add_argument('--start',type=int,default=0)
 parser.add_argument('--limit',type=int,default=30)
 parser.add_argument('--all',action='store_true')
 args=parser.parse_args()
 if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Official registry mode required')
 if not INDEX.is_file():raise RuntimeError('Indexed source manifest missing')
 with INDEX.open(encoding='utf-8-sig',newline='') as f:inventory=list(csv.DictReader(f))
 assert len(inventory)==520,'Inventory changed; stop and reconcile'
 first=0 if args.all else max(0,args.start)
 last=len(inventory) if args.all else min(len(inventory),first+args.limit)
 OUT.mkdir(parents=True,exist_ok=True)
 prior=set(ExcelPriceIntake.objects.values_list('source_sha256','worksheet','original_row'))
 formal_start=PricePublication.objects.count()
 before=(NativeExcelSource.objects.count(),NativeExcelPriceCandidate.objects.count())
 results=[];counts=Counter()
 for ix in range(first,last):
  item=inventory[ix]
  result=ingest_file(item,prior,before[1])
  result['inventory_index']=ix
  results.append(result)
  counts[result['state']]+=1
  if (ix-first+1)%10==0 or ix+1==last:
   print('BATCH_PROGRESS',ix+1,'of',len(inventory),'NEW_PRICE_ROWS',
         sum(x.get('new_rows',0) for x in results),'STATES',dict(counts),flush=True)
 assert PricePublication.objects.count()==formal_start
 report={'timestamp_utc':datetime.now(timezone.utc).isoformat(),'parser_version':VERSION,
   'first_inventory_index':first,'last_inventory_index_exclusive':last,'file_state_counts':dict(counts),
   'new_candidate_rows_this_run':sum(x.get('new_rows',0) for x in results),
   'old_excel_row_evidence_skipped':sum(x.get('skipped_legacy',0) for x in results),
   'new_rows_with_amount_mismatches':sum(x.get('amount_mismatches',0) for x in results),
   'source_total_in_registry':NativeExcelSource.objects.count(),
   'native_excel_pending_rows_in_registry':NativeExcelPriceCandidate.objects.count(),
   'price_publications_unchanged':True,'source_originals_untouched':True,
   'detailed_files':results}
 target=OUT/f'batch-{first:04d}-{last:04d}-report.json'
 target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print('BATCH_DONE',json.dumps({k:v for k,v in report.items() if k!='detailed_files'},ensure_ascii=True),flush=True)

if __name__=='__main__':
 main()

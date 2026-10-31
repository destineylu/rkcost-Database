"""Native-Excel supplemental multilingual header parser V2.

Never updates or deletes V1 source receipts. Adds only newly verified source-cell
locations as EXTRACTED_UNREVIEWED; conflicting interpretations are quarantined.
No inference for missing unit-price/quantity, no OCR, no price publication.
"""
import argparse,csv,hashlib,json,re,sys,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django
django.setup()
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
from django.db import transaction
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,ExcelPriceIntake,PricePublication
import scripts.ingest_native_reorganized_excel as core
from scripts.ingest_native_reorganized_excel import OUT,INDEX,SOURCE_ROOT,VERSION,sha_file,parse_file,digest

def norm(s):
 return re.sub(r'[\s\r\n:：\-()（）\[\]【】.。/\u3000,，]+','',core.text(s)).lower()
def rank(field,label):
 s=norm(label)
 if not s or len(s)>80:return 0
 if field=='name':
  if ('描述' in s or 'description' in s):return 50
  if any(x in s for x in ['项目名称','清单项目名称','工作内容','项目内容','材料名称','设备名称','工程名称','子目名称','施工项目']):return 45
  if s in ('名称','服务名称','产品名称'):return 38
  if s in ('项目','item项目','item'):return 15
  return 0
 if field=='unit':
  if any(x in s for x in ('单价','price','金额','amt','总价','合价')):return 0
  if s in ('单位','unit单位','unit','计量单位','measurementunit'):return 45
  return 0
 if field=='quantity':
  if any(x in s for x in ['单价','总价','合价','金额','报价']):return 0
  if any(x in s for x in ['工程量','计量数量','工程数量','采购数量','数量','qty','quantity']):return 45
  return 0
 if field=='rate':
  if any(x in s for x in ['合价','总价','金额','合计']):return 0
  if any(x in s for x in ('综合单价','除税综合单价','含税单价','不含税单价','单位价格','unitprice','单价','priceunit')):
   return 48
  return 0
 if field=='amount':
  if '单价' in s or 'unitprice' in s or '费率' in s:return 0
  if any(x in s for x in ('合价','金额','总价','小计金额','合计金额','合计价','amtrmb','amount','amt')):return 45
  if s in ('合计','小计','subtotal'):return 35
  return 0
 if field=='sequence':
  return 35 if s in ('序号','编号','item项目','item','项次','清单编号') else 0
 if field=='spec':
  return 28 if any(x in s for x in ('规格型号','规格','项目特征','材质','型号','技术参数')) else 0
 return 0

def better_header(values):
 cells=[core.text(v) for v in values[:100]]
 out={}
 required=['name','unit','quantity','rate','amount']
 for field in required+['sequence','spec']:
  possibilities=sorted([(rank(field,v),idx) for idx,v in enumerate(cells)],key=lambda x:(-x[0],x[1]))
  if possibilities and possibilities[0][0]>=15:
   out[field]=possibilities[0][1]
 if not set(required).issubset(out) or len({out[k] for k in required})!=5:
  return None
 return out

def process(source,old_rows):
 path=SOURCE_ROOT/source.relative_path
 if not path.is_file() or sha_file(path)!=source.source_sha256:
  return {'state':'ORIGINAL_CHANGED_OR_MISSING','source':source.relative_path,'created':0}
 original=core.find_header
 core.find_header=better_header
 try:
  inventory={'working_stage':source.document_stage_candidate,
             'building_hint':source.building_hint,'sha256':source.source_sha256}
  candidates,sheets,prior_skips,findings=parse_file(path,inventory,old_rows)
 finally:core.find_header=original
 existing={(s,r):h for s,r,h in NativeExcelPriceCandidate.objects.filter(source=source)
           .values_list('worksheet','source_row','row_fingerprint')}
 added=[];conflicts=[]
 for row in candidates:
  key=(row['worksheet'],row['row'])
  if key in existing:
   if row['row_fingerprint']!=existing[key]:
    conflicts.append({'sheet':row['worksheet'],'row':row['row'],'state':'DIFFERENT_HEADER_MAPPING_REVIEW'})
   continue
  added.append(NativeExcelPriceCandidate(
    source=source,worksheet=row['worksheet'],source_row=row['row'],
    original_sequence=row['original_sequence'],building=row['building'],
    table_header_row=row['table_header_row'],item_name=row['item_name'],
    specification=row['specification'],unit=row['unit'],
    quantity_raw=row['quantity_raw'],unit_price_raw=row['unit_price_raw'],
    amount_raw=row['amount_raw'],recomputed_amount=row['recomputed_amount'],
    amount_check=row['amount_check'],source_columns=row['source_columns'],
    price_stage_candidate=row['price_stage_candidate'],row_fingerprint=row['row_fingerprint'],
    review_state='EXTRACTED_UNREVIEWED'))
 with transaction.atomic():
  NativeExcelPriceCandidate.objects.bulk_create(added,batch_size=200)
 return {'state':'V2_ADDITIONAL_ROWS' if added else 'V2_NO_ADDITIONAL_ROWS',
         'source':source.relative_path,'created':len(added),'conflicts':conflicts,
         'old_evidence_skipped':prior_skips,
         'mismatch_new':sum(x.amount_check=='MONEY_MISMATCH_REVIEW' for x in added),
         'header_sheets':sum(v['header_found'] for v in findings.get('sheets',{}).values())}

def main():
 parser=argparse.ArgumentParser()
 parser.add_argument('--start',type=int,default=0)
 parser.add_argument('--limit',type=int,default=90)
 args=parser.parse_args()
 with INDEX.open(encoding='utf-8-sig',newline='') as f:inventory=list(csv.DictReader(f))
 old_rows=set(ExcelPriceIntake.objects.values_list('source_sha256','worksheet','original_row'))
 snapshot={s.relative_path:s for s in NativeExcelSource.objects.all()}
 assert len(snapshot)==520,'V1 must have registered all sources first'
 first=max(0,args.start);last=min(520,first+args.limit)
 results=[];counts=Counter()
 initial_formal=PricePublication.objects.count()
 for index in range(first,last):
  row=inventory[index];src=snapshot[row['relative_path']]
  if src.source_sha256!=row['sha256']:
   raise RuntimeError('Frozen index hash changed: '+row['relative_path'])
  r=process(src,old_rows);r['index']=index
  results.append(r);counts[r['state']]+=1
  if (index-first+1)%20==0:print('V2_PROGRESS',index+1,'of 520','created',sum(x['created'] for x in results),flush=True)
 assert PricePublication.objects.count()==initial_formal
 report={'version':'NATIVE_EXCEL_MULTILINGUAL_HEADER_V2',
   'generated_utc':datetime.now(timezone.utc).isoformat(),'begin':first,'end':last,
   'new_candidates':sum(x['created'] for x in results),'review_conflicts':sum(len(x.get('conflicts',[])) for x in results),
   'mismatch_added':sum(x.get('mismatch_new',0) for x in results),
   'file_state_counts':dict(counts),'source_mutations':0,'formal_price_publications':0,
   'total_candidates':NativeExcelPriceCandidate.objects.count(),'files':results}
 dest=OUT/f'batch-v2-{first:04d}-{last:04d}-report.json'
 dest.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print('V2_DONE',json.dumps({k:v for k,v in report.items() if k!='files'},ensure_ascii=True),flush=True)
if __name__=='__main__':main()

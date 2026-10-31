"""Classify previously unresolved original Excel layouts; read-only, no OCR.

Unlike a document-name heuristic, inspect real workbook sheet/rows and report
whether structural BOQ columns occur on 1-row or multi-row headers. Does not
claim that files in an 'OTHER' class contain no prices.
"""
from pathlib import Path
import os,sys,csv,json,re
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence
from scripts.ingest_native_reorganized_excel import iter_workbook, SOURCE_ROOT,find_header,text,number
from scripts.extend_native_reorganized_excel_v2 import better_header,rank
OUT=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
NONPRICE_NAMES=('移交目录','档案移交','移交书','会议纪要','清标疑问卷','答疑回复','谈判纪要','项目进度','进度计划',
                '技术参数','付款申请','审批单','工程量计算式','工程量计算表','询价记录','报价比较表','对比表')
COMPONENT_SHEET=('单价分析','单价组成','成本分析','综合单价分析','4.8 综合单价','费率表')
def merge_header(a,b):
 n=max(len(a),len(b))
 return [' '.join((text(a[i]) if i<len(a) else '',text(b[i]) if i<len(b) else '')).strip() for i in range(n)]
def conservative_header(row):
 vals=[text(x) for x in row[:65]]
 keys=('name','unit','quantity','rate','amount')
 cols={}
 for k in keys+('sequence','spec'):
  pairs=sorted(((rank(k,v),i) for i,v in enumerate(vals)),reverse=True)
  if pairs and pairs[0][0]>=35:
   high=pairs[0][0]
   if sum(score==high for score,i in pairs)>1 and k in keys:return None
   cols[k]=pairs[0][1]
 if not set(keys).issubset(cols) or len({cols[k] for k in keys})!=5:return None
 return cols
def probe(src):
 path=SOURCE_ROOT/src.relative_path
 sheets=Counter();headers=[];samples=[]
 for sheet,iterator,error in iter_workbook(path):
  if error:
   sheets['PARSER_ERROR']+=1;continue
  if any(term in sheet.lower() for term in COMPONENT_SHEET):
   sheets['COST_COMPONENT_SHEET']+=1;continue
  window=[]
  seen=0
  for ix,values in iterator:
   seen+=1
   if ix>230:break
   if not any(x is not None and text(x).strip() for x in values):continue
   vals=list(values[:65]);window.append((ix,vals))
   if len(window)>3:window.pop(0)
   single=find_header(vals) or better_header(vals)
   if single and 'name' in single and 'unit' in single:
    headers.append({'sheet':sheet,'row':ix,'kind':'SINGLE_HEADER','cols':single})
    sheets['SINGLE_HEADER_FOUND']+=1
   if len(window)>=2:
    previous=window[-2]
    if previous[0] in (ix-1,ix-2):
     combined=merge_header(previous[1],vals)
     two=conservative_header(combined)
     if two and not conservative_header(vals):
      headers.append({'sheet':sheet,'row':ix,'kind':'SPLIT_HEADER','cols':two,
                      'rows':[previous[0],ix]})
      sheets['SPLIT_HEADER_FOUND']+=1
   if seen<=24 and ix<=80:
    if any('数量' in text(v) or '单价' in text(v) or '合价' in text(v) or '金额' in text(v) for v in vals):
     samples.append({'sheet':sheet,'row':ix,'keywords':[
        f'{col+1}:{text(v)[:55]}' for col,v in enumerate(vals) if any(x in text(v) for x in ('单价','工程量','数量','金额','合价'))][:8]})
 if headers:
  category='SPLIT_HEADER_POTENTIAL' if any(x['kind']=='SPLIT_HEADER' for x in headers) else 'HEADER_FOUND_BUT_PRIOR_EXTRACT_NO_ROWS'
 elif any(k in src.relative_path.split(chr(92))[-1] for k in NONPRICE_NAMES):
  category='FILENAME_NON_PRICE_LIKELY'
 elif sheets.get('COST_COMPONENT_SHEET') and len(sheets)==1:
  category='ONLY_COST_COMPONENT_ANALYSIS'
 elif samples:category='PRICE_COLUMNS_UNRECOGNIZED_LAYOUT'
 else:category='NO_PRICED_COLUMNS_IN_FIRST_230_ROWS'
 return {'relative_path':src.relative_path,'source_id':str(src.pk),'stage':src.document_stage_candidate,
         'legacy_skipped':src.skipped_existing_rows,'file_sha256':src.source_sha256,
         'category':category,'sheet_findings':dict(sheets),'header_examples':headers[:20],
         'header_keyword_samples':samples[:8]}
def main():
 full_ids=set(NativeExcelPriceCandidate.objects.values_list('source_id',flat=True))
 partial_ids=set(NativeExcelPartialPriceEvidence.objects.values_list('source_id',flat=True))
 existing_old=set(NativeExcelSource.objects.filter(skipped_existing_rows__gt=0).values_list('id',flat=True))
 candidates=list(NativeExcelSource.objects.exclude(pk__in=full_ids|partial_ids|existing_old).order_by('relative_path'))
 assert len(candidates)==371,len(candidates)
 findings=[];breakdown=Counter()
 for i,src in enumerate(candidates):
  try:
   item=probe(src)
  except Exception as exc:
   item={'relative_path':src.relative_path,'source_id':str(src.pk),'stage':src.document_stage_candidate,
         'category':'READ_EXCEPTION','error_type':type(exc).__name__,'message':str(exc)[:260]}
  findings.append(item);breakdown[item['category']]+=1
  if (i+1)%70==0:print('CLASSIFIED',i+1,'/',len(candidates),dict(breakdown),flush=True)
 with (OUT/'371-layout-classification.csv').open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=['relative_path','source_id','stage','category','legacy_skipped',
           'file_sha256','sheet_findings','header_examples','header_keyword_samples'],extrasaction='ignore')
  writer.writeheader()
  for x in findings:writer.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v for k,v in x.items()})
 report={'timestamp':datetime.now(timezone.utc).isoformat(),'source_files_checked':len(candidates),
         'counts':dict(breakdown),'findings':findings,'source_files_changed':0,
         'note':'Heuristic source layout categories; NOT proof that a workbook has no pricing.'}
 (OUT/'371-layout-classification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print('CLASSIFICATION_SUMMARY',json.dumps({k:v for k,v in report.items() if k!='findings'},ensure_ascii=True))
if __name__=='__main__':main()

"""V5 targeted original-Excel extraction: explicit Chinese split headers and quote lists.

Scan unresolved sources only. NO OCR, source mutations or formal publication.
Data rules:
- main BOQ: item, unit, quantity, rate, amount all explicitly present;
  verify amount arithmetic, row physical source and source-hash.
- rate-only documents go to isolated partial evidence (no invented quantity).
- two-line '金额' -> '工程量、综合单价、合计' headings supported.
- require at least two consistent rows in a segment (single-row is not enough
  to validate an uncertain mapping); large segments >=90% consistent.
- avoid duplicate sheet-row already in Registry, prevent same-row dual candidates.
"""
import os,sys,re,csv,json,hashlib,argparse
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
from collections import Counter,defaultdict
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.db import transaction
from backend.core.models import (NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,
                                 ExcelPriceIntake,PricePublication)
from scripts.ingest_native_reorganized_excel import (iter_workbook,SOURCE_ROOT,sha_file,text,number,
    safe_name,row_building)
from scripts.extend_native_reorganized_excel_v2 import norm
from scripts.classify_371_native_excel_layouts import COMPONENT_SHEET
OUT=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
VERSION='NATIVE_V5_CHINESE_BOQ_HEADER_1'
AMT=Decimal('0.01')
HEADS={
 'name':['施工内容','工程内容','项目名称','工程名称','名称','项目内容','清单项目名称',
         '材料名称','标识名称','物料名称','服务内容','描述','组成类型','产品特性','工作内容','分项工程'],
 'unit':['计量单位','单位'],
 'qty':['工程量','工程数量','计量数量','数量','qty','工程量m','工程量平方米'],
 'rate':['综合单价','除税单价','不含税单价','含税单价','报价单价','单价','合同单价','制作单价','单价元',
         '税前单价','unitprice','不含税价','含税价','报价','东毅久报价','泰博瑞达报价','泰双英报价'],
 'amount':['合计金额','除税合价','含税合价','工程合价','总价','合价','小计金额','金额','小计','合计','总价元','报价金额'],
 'spec':['规格型号','规格参数','项目特征','材质工艺','产品特性','规格','型号','技术要求','工作内容','备注'],
 'seq':['序号','项目编码','编号','清单编号','物料编号','标识编号']
}
BLOCK_SHEETS=('汇总','summary','投标总价','报价汇总','单价分析','成本分析','组价分析','单价组成','价格分析',
              '工程量计算','清标对比','单价构成','工程造价汇总','综合单价分析')
NONITEM=('subtotal','sub-total','total','合计','小计','汇总','计税','税金','规费','暂列','项目总价','材料费','措施费总价',
         '报价合计','税费','优惠至','公司运营管理费','投标总价','总报价','变更金额合计')
def choose(fields,keywords,avoid=()):
 ranked=[]
 for i,x in enumerate(fields):
  word=norm(x)
  if not word or len(word)>54 or any(t in word for t in avoid):continue
  for key in keywords:
   token=norm(key)
   if word==token:
    ranked.append((100+len(token)/100,i));break
   if len(token)>=2 and (word.startswith(token) or word.endswith(token)) and len(word)<=len(token)+11:
    ranked.append((70+len(token)/100,i));break
 if not ranked:return None
 ranked.sort(reverse=True)
 if len(ranked)>1 and ranked[0][0]==ranked[1][0]:return None
 return ranked[0][1]
def header(cols):
 arr=[text(x).replace('\n',' ') for x in cols[:65]]
 out={}
 for k,patterns in HEADS.items():
  avoid=()
  if k=='unit':avoid=('单价','价格','总价','金额')
  elif k=='qty':avoid=('价格','单价','价款','金额','合价','总价')
  elif k=='rate':avoid=('金额','合计金额','合价','总价','暂估','费率','税率')
  elif k=='name':avoid=('项目特征','计量','单位','单价','工程量','金额')
  elif k=='amount':avoid=('单价','税率','综合单价','费率')
  found=choose(arr,patterns,avoid)
  if found is not None:out[k]=found
 required=('name','unit','rate')
 if not all(k in out for k in required):return None
 if len({out[k] for k in out})!=len(out):
  # Optional spec/sequence sometimes duplicate name in a header
  for k in ('spec','seq'):
   if k in out and any(out[k]==v for other,v in out.items() if k!=other):del out[k]
 if len({out[k] for k in required})!=3:return None
 return out
def hdr_merged(a,b):
 n=max(len(a),len(b))
 # Prefer the specific second-row heading where both rows specify a role
 arr=[(text(b[i]) if i<len(b) and text(b[i]).strip() else (text(a[i]) if i<len(a) else '')) for i in range(n)]
 return arr
def is_valid_item(name):
 if not safe_name(name):return False
 s=name.strip().lower()
 if any(k in s for k in NONITEM):return False
 if s in ('报价清单','预算清单','合同清单','机械费','人工费','材料费','其他费用'):return False
 return True
def data_from_header(values,cols,name_state):
 def cell(k):
  i=cols.get(k)
  return text(values[i]).strip() if i is not None and i<len(values) else ''
 name=cell('name')
 # Some sheets have a merged item heading with material name in a separate description column.
 if not is_valid_item(name):
  return None
 q=number(cell('qty')) if 'qty' in cols else None
 rate=number(cell('rate'))
 amt=number(cell('amount')) if 'amount' in cols else None
 unit=cell('unit')
 if not unit or len(unit)>60 or unit in ('元','金额','合计','小计'):return None
 if rate is None or rate<0 or rate>Decimal('1e12'):return None
 if 'qty' in cols and 'amount' in cols:
  if q is None or amt is None or q<=0 or amt<0:return None
  status='MATCH' if abs((q*rate).quantize(AMT,rounding=ROUND_HALF_UP)-amt.quantize(AMT,rounding=ROUND_HALF_UP))<=Decimal('.02') else 'FAIL'
 else:
  if q is not None or amt is not None:return None
  status='RATE_ONLY'
 return {'name':name[:400],'unit':unit,'qty_raw':cell('qty')[:160],
         'rate_raw':cell('rate')[:160],'amount_raw':cell('amount')[:160],
         'spec':cell('spec')[:1400],'sequence':cell('seq')[:65],
         'status':status,'rate_header_col':cols['rate']+1,'source_columns':{k:v+1 for k,v in cols.items()}}
def scan_file(source,occupied,old,commit=False):
 path=SOURCE_ROOT/source.relative_path
 if not path.exists() or sha_file(path)!=source.source_sha256:return {'status':'MISSING_OR_CHANGED','new_complete':0,'new_rate_only':0}
 proposed=[];incomplete=[];spreadsheets=0;headers=0;match_segments=0;rejected=Counter();examples=[];seen=set()
 for sheet,stream,err in iter_workbook(path):
  if err or stream is None:rejected['SHEET_READ_ERROR']+=1;continue
  if any(tag in sheet.lower() for tag in BLOCK_SHEETS):rejected['NONDETAIL_SHEET']+=1;continue
  spreadsheets+=1
  active=None;previous=None;building=(source.building_hint if source.building_hint in ('A座','B座','C座') else 'UNKNOWN')
  if sheet.strip() in ('A座','B座','C座'):
   building=sheet.strip() if building=='UNKNOWN' or building==sheet.strip() else 'UNKNOWN'
  def flush():
   nonlocal match_segments
   if not active:return
   arr=active['records'];full=[r for r in arr if r['status'] in ('MATCH','FAIL')]
   good=[r for r in arr if r['status']=='MATCH'];bad=[r for r in arr if r['status']=='FAIL']
   short=len(full) in (2,3)
   # A mandatory exact column header and >=2 matches; for longer segments >=90% consistent
   valid=len(good)>=2 and (len(bad)==0 if short else len(good)/len(full)>=0.90)
   if valid:
    match_segments+=1
    for r in good:
     if r['position'] in occupied or r['position'] in seen or r['old_key'] in old:continue
     seen.add(r['position']);core={
       'item':r['name'],'unit':r['unit'],'qty':r['qty_raw'],'rate':r['rate_raw'],
       'amount':r['amount_raw'],'spec':r['spec'],'sheet':sheet,
       'row':r['position'][1],'columns':r['source_columns'],'building':r['building']}
     finger=hashlib.sha256(json.dumps(core,ensure_ascii=False,sort_keys=True).encode('utf8')).hexdigest()
     proposed.append(NativeExcelPriceCandidate(source=source,worksheet=sheet,source_row=r['position'][1],
      original_sequence=r['sequence'],building=r['building'],table_header_row=r['header_row'],
      item_name=r['name'],specification=r['spec'],unit=r['unit'],quantity_raw=r['qty_raw'],
      unit_price_raw=r['rate_raw'],amount_raw=r['amount_raw'],
      recomputed_amount=str((number(r['qty_raw'])*number(r['rate_raw'])).quantize(AMT,rounding=ROUND_HALF_UP)),
      amount_check='MONEY_MATCH',source_columns={**r['source_columns'],'v5_rule':VERSION,
       'v5_building_label_conflict':bool(source.building_hint in ('A座','B座','C座') and
          sheet.strip() in ('A座','B座','C座') and sheet.strip()!=source.building_hint)},
      price_stage_candidate=source.document_stage_candidate+'_UNCONFIRMED',
      row_fingerprint=finger,review_state='EXTRACTED_UNREVIEWED'))
     if len(examples)<5:examples.append({'worksheet':sheet,'row':r['position'][1],'name':r['name'][:45],
          'qty':r['qty_raw'],'rate':r['rate_raw'],'amount':r['amount_raw']})
   if 'qty' not in active['cols'] and 'amount' not in active['cols']:
    # Rate-only: no quantity, no amount, explicit price header, at least 2 items.
    found=[x for x in arr if x['status']=='RATE_ONLY']
    if len(found)>=2:
     for r in found:
      if r['position'] in occupied or r['position'] in seen or r['old_key'] in old:continue
      seen.add(r['position'])
      core={'item':r['name'],'rate':r['rate_raw'],'unit':r['unit'],'source':source.source_sha256,
             'sheet':sheet,'row':r['position'][1]}
      fp=hashlib.sha256(json.dumps(core,ensure_ascii=False,sort_keys=True).encode('utf8')).hexdigest()
      incomplete.append(NativeExcelPartialPriceEvidence(source=source,worksheet=sheet,
       source_row=r['position'][1],building=r['building'],item_name=r['name'],
       specification=r['spec'],unit_raw=r['unit'],quantity_raw='',unit_price_raw=r['rate_raw'],
       amount_raw='',evidence_kind='CURRENT_UNIT_PRICE_ONLY',
       rate_header=(active['raw_rate_header'][:180] or '原表单价栏')+f'（第{r["rate_header_col"]}列）',
       source_columns={**r['source_columns'],'v5_rule':VERSION},
       amount_check='NOT_APPLICABLE',row_fingerprint=fp,review_state='INCOMPLETE_REVIEW_ONLY'))
  for rowid,values in stream:
   vals=list(values[:65])
   if not any(text(x).strip() for x in vals):continue
   newbuilding=row_building(vals)
   if newbuilding:building=newbuilding
   direct=header(vals)
   joined=header(hdr_merged(previous[1],vals)) if previous and rowid-previous[0]<=2 else None
   # Combined header is used only if the current row carries explicit role labels
   # for quantity/rate/amount (avoid hallucinated roles from obsolete headings)
   selected=None
   if direct and ('qty' in direct and 'amount' in direct or 'qty' not in direct and 'amount' not in direct):
    selected=direct
   elif joined and (any('量' in text(v) or '数量' in text(v) for v in vals) and
                    any('价' in text(v) or '计' in text(v) for v in vals)):
    selected=joined
   if selected:
    flush()
    active={'cols':selected,'header':rowid,'records':[],
           'raw_rate_header':text(vals[selected['rate']]) if selected['rate']<len(vals) else ''}
    headers+=1
    previous=(rowid,vals)
    continue
   if active:
    record=data_from_header(vals,active['cols'],None)
    if record:
     record.update(position=(sheet,rowid),old_key=(source.source_sha256,sheet,rowid),
         building=building,header_row=active['header'])
     active['records'].append(record)
   previous=(rowid,vals)
  flush()
 with transaction.atomic() if commit else __import__('contextlib').nullcontext():
  if commit and proposed:NativeExcelPriceCandidate.objects.bulk_create(proposed,batch_size=170)
  if commit and incomplete:NativeExcelPartialPriceEvidence.objects.bulk_create(incomplete,batch_size=170)
 return {'status':'RECOVERED' if proposed or incomplete else 'NO_RELIABLE_DETAIL',
         'new_complete':len(proposed),'new_rate_only':len(incomplete),
         'sheets_checked':spreadsheets,'headers_found':headers,'validated_segments':match_segments,
         'examples':examples,'rejected':dict(rejected)}
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--commit',action='store_true');ap.add_argument('--start',type=int,default=0);ap.add_argument('--limit',type=int,default=362)
 args=ap.parse_args()
 assert PricePublication.objects.count()==0
 all_sources=list(NativeExcelSource.objects.order_by('relative_path'))
 oldsource={x.pk for x in all_sources if x.skipped_existing_rows}
 fullsource=set(NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').values_list('source_id',flat=True))
 partialsource=set(NativeExcelPartialPriceEvidence.objects.values_list('source_id',flat=True))
 manifest_path=OUT/'v5-original-362-manifest.json'
 if manifest_path.exists():
  frozen=json.loads(manifest_path.read_text(encoding='utf8'))
  ids=frozen['source_ids']
  assert len(ids)==362
  byid={str(x.pk):x for x in all_sources}
  sources=[byid[uid] for uid in ids]
 else:
  sources=[x for x in all_sources if x.pk not in (oldsource|fullsource|partialsource)]
  assert len(sources)==362,len(sources)
  manifest_path.write_text(json.dumps({'source_ids':[str(x.pk) for x in sources],
       'source_sha256':[x.source_sha256 for x in sources],
       'relative_paths':[x.relative_path for x in sources]},ensure_ascii=False,indent=2),encoding='utf8')
 assert len(sources)==362,len(sources)
 assert [x.source_sha256 for x in sources]==json.loads(manifest_path.read_text(encoding='utf8'))['source_sha256']
 old=set(ExcelPriceIntake.objects.values_list('source_sha256','worksheet','original_row'))
 occupied=defaultdict(set)
 for sid,sh,r in NativeExcelPriceCandidate.objects.values_list('source_id','worksheet','source_row'):occupied[sid].add((sh,r))
 for sid,sh,r in NativeExcelPartialPriceEvidence.objects.values_list('source_id','worksheet','source_row'):occupied[sid].add((sh,r))
 results=[];counts=Counter()
 for i in range(args.start,min(args.start+args.limit,len(sources))):
  src=sources[i]
  try:res=scan_file(src,occupied[src.pk],old,commit=args.commit)
  except Exception as exc:res={'status':'PARSER_ERROR','new_complete':0,'new_rate_only':0,
       'exception':type(exc).__name__,'message':str(exc)[:200]}
  results.append({'index':i,'source':src.relative_path,'source_id':str(src.pk),**res})
  counts[res['status']]+=1;counts['new_full']+=res['new_complete'];counts['new_rate_only']+=res['new_rate_only']
  if (i-args.start+1)%45==0:print('V5_PROGRESS',i+1,dict(counts),flush=True)
 assert PricePublication.objects.count()==0
 report={'generated_utc':datetime.now(timezone.utc).isoformat(),'mode':'commit' if args.commit else 'dryrun',
   'range':[args.start,min(args.start+args.limit,len(sources))],'counts':dict(counts),
   'complete_total':NativeExcelPriceCandidate.objects.count(),
   'partial_total':NativeExcelPartialPriceEvidence.objects.count(),'sources':results}
 OUT.mkdir(exist_ok=True,parents=True)
 (OUT/f'v5-{report["mode"]}-{args.start:04d}-{args.start+len(results):04d}.json').write_text(
   json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print('V5_BATCH',json.dumps({k:v for k,v in report.items() if k!='sources'},ensure_ascii=True),flush=True)
if __name__=='__main__':main()

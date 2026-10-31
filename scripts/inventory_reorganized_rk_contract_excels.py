"""Read-only inventory of reorganized 2025-2026 RK contracts and native Excel.

Never edits source files, never re-runs PDF OCR, never approves pricing.
Only writes a source inventory, review queue, and summary into runtime/registry.
"""
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone
import csv,hashlib,json,re,zipfile,xml.etree.ElementTree as ET,os,sys
WORKSPACE=Path(__file__).resolve().parents[1]
ROOT=WORKSPACE/'融科'/'融科2025-2026合同成本'
OUTPUT=WORKSPACE/'runtime/registry/reorganized_2025_2026_excel'
PREVIOUS=Path(r'F:\程序\database-materials\bulk-batch-002\processing-register.csv')
EXCEL={'.xlsx','.xls','.xlsm'}
CODE=re.compile(r'RK[-_ ]F[-_ ](?:[A-Z]{2,5})[-_ ]20(?:2[0-9])[-_ ]\d{2,4}',re.I)
SHEET_NS='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
DEF_HEADERS=['relative_path','business_directory','project_group','contract_codes','building_hint',
'working_stage','stage_reason','supplier_candidate','extension','size_bytes','sha256',
'duplicate_hash_group','previous_source_ids','native_excel_status','worksheet_count',
'worksheet_names','import_decision','review_reasons']
COST_WORDS=['报价','工程量清单','合同清单','合同预算','合同价','综合单价','分部分项','控制价','结算账目','结算帐目','预算书','工程预算','费用清单','报价清单','费用明细','材料清单']
EXCLUSION_WORDS=['移交目录','档案移交','通讯录','工程进度','会议纪要','开票','发票','考勤','签到','人员名单','电梯巡检','疑问卷','澄清函','审批表']
def hfile(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for part in iter(lambda:f.read(1024*1024),b''):h.update(part)
 return h.hexdigest()
def stage(path):
 parts=path.parts
 dirs='\\'.join(parts[:-1]);name=path.name
 if '评标' in dirs or '清标' in dirs or '清标' in name:return 'BID_COMPARISON','评标/清标资料'
 if '投标' in dirs or '投标报价' in name:return 'BID_SUBMISSION','投标人报价，不能认作合同成交价'
 if '招标' in dirs or '招标清单' in name:return 'TENDER_BASE','招标阶段基准清单'
 if '结算' in dirs or '结算' in name:return 'SETTLEMENT','结算与结算明细'
 if '变更' in dirs or '增减' in name or '签证' in name:return 'CHANGE','项目变更/增减'
 if '补充协议' in dirs or '补充协议' in name:return 'SUPPLEMENT','补充协议或合同价调整'
 if '合同' in dirs or '合同' in name:return 'CONTRACT_ATTACHMENT','合同阶段附件/清单候选，不等于已签确认'
 if '预算' in name or '测算' in name:return 'BUDGET','预算或成本测算'
 if '报价' in dirs or '报价' in name:return 'QUOTATION','报价阶段待确认'
 return 'OTHER','业务类型不明确'
def excel_meta(path):
 if path.suffix.lower()=='.xls':return 'XLS_LEGACY_NEEDS_READER',[],None
 try:
  with zipfile.ZipFile(path) as z:
   if 'xl/workbook.xml' not in z.namelist():return 'INVALID_XLSX_NO_WORKBOOK',[],None
   raw=z.read('xl/workbook.xml')
   doc=ET.fromstring(raw)
   sheets=[s.get('name') or '' for s in doc.findall('.//'+SHEET_NS+'sheet')]
   encrypted=any(x.startswith('EncryptedPackage') for x in z.namelist())
   return ('ENCRYPTED' if encrypted else 'OOXML_METADATA_READABLE'),sheets,None
 except (OSError,zipfile.BadZipFile,ET.ParseError,RuntimeError) as e:
  return 'OPEN_ERROR',[],type(e).__name__
def building(path):
 value=str(path)
 keys=[]
 for k in ['A座','B座','C座']:
  if k in value:keys.append(k)
 if 'ABC座' in value or 'AC座' in value:return 'MULTI_BUILDING_UNSPLIT'
 return keys[0] if len(keys)==1 else 'MULTI_BUILDING_UNSPLIT' if len(keys)>1 else 'UNKNOWN'
def project_group_for(parts):
 if len(parts)<3:return 'PENDING_PROJECT_GROUP'
 first=parts[0];second=parts[1]
 if len(parts)>=4 and (re.fullmatch(r'20\d\d年',second) or
         (first=='装修恢复' and second in ('A座实施','B座实施','C座实施'))):
  return parts[2]
 return second
def candidate_supplier(parts):
 # Never infer an approved supplier from names of tender round folders.
 return 'PENDING_VERIFIED_SUPPLIER_LINK'
def main():
 assert ROOT.is_dir(),ROOT
 OUTPUT.mkdir(parents=True,exist_ok=True)
 previous=defaultdict(list)
 if PREVIOUS.exists():
  with PREVIOUS.open(encoding='utf-8-sig',newline='') as f:
   for row in csv.DictReader(f):
    if row.get('sha256'):previous[row['sha256']].append(row['source_id'])
 files=sorted((x for x in ROOT.rglob('*') if x.is_file()),key=lambda x: str(x).casefold())
 inventory=[];excel=[];hashes=defaultdict(list);type_counts=Counter();stage_counts=Counter()
 for i,p in enumerate(files):
  rel=p.relative_to(ROOT)
  types=rel.parts
  ext=p.suffix.lower()
  type_counts[ext]+=1
  if ext not in EXCEL:
   inventory.append({'relative_path':str(rel),'extension':ext,
                     'business_directory':types[0],
                     'size_bytes':p.stat().st_size,'sha256':''})
   continue
  digest=hfile(p)
  hashes[digest].append(str(rel))
  s,reason=stage(rel)
  codes=sorted({x.upper().replace('_','-').replace(' ','-') for x in CODE.findall(str(rel))})
  # Stage/provenance metadata; do not claim any identity or price stage as approved.
  project=project_group_for(types)
  status,sheets,error=excel_meta(p)
  reasons=[]
  if not codes:reasons.append('CONTRACT_NUMBER_NOT_CONFIRMED')
  if s in ('BID_COMPARISON','BID_SUBMISSION','TENDER_BASE'):reasons.append('DO_NOT_USE_AS_SIGNED_CONTRACT_PRICE')
  if s in ('SUPPLEMENT','CHANGE','SETTLEMENT'):reasons.append('DO_NOT_SUM_WITH_ORIGINAL_BOQ')
  if status!='OOXML_METADATA_READABLE':reasons.append(status)
  if not any(x in str(rel) for x in COST_WORDS):
   reasons.append('PRICE_SHEET_MUST_BE_IDENTIFIED')
  if any(x in p.name for x in EXCLUSION_WORDS):reasons.append('POSSIBLY_NONPRICE_DOCUMENT')
  if len(codes)>1:reasons.append('MULTIPLE_CONTRACT_CODES')
  row={
   'relative_path':str(rel),'business_directory':types[0],
   'project_group':project,'contract_codes':';'.join(codes),'building_hint':building(rel),
   'working_stage':s,'stage_reason':reason,'supplier_candidate':candidate_supplier(types),
   'extension':ext,'size_bytes':p.stat().st_size,'sha256':digest,'duplicate_hash_group':'',
   'previous_source_ids':';'.join(sorted(set(previous[digest]))),
   'native_excel_status':status,'worksheet_count':len(sheets),
   'worksheet_names':' | '.join(sheets[:50]),'import_decision':'PENDING_CATALOG_REVIEW',
   'review_reasons':';'.join(reasons)
  }
  excel.append(row)
  stage_counts[s]+=1
  inventory.append({k:row.get(k,'') for k in ('relative_path','extension','business_directory','size_bytes','sha256')})
  if len(excel)%100==0:print('READ_ONLY_EXCEL_INDEX_PROGRESS',len(excel),flush=True)
 dup_groups={sha:f'DUP-{idx:04d}' for idx,(sha,paths) in enumerate(
   sorted(((sha,paths) for sha,paths in hashes.items() if len(paths)>1)),start=1)}
 for row in excel:
  if row['sha256'] in dup_groups:
   row['duplicate_hash_group']=dup_groups[row['sha256']]
   row['review_reasons']+=';IDENTICAL_CONTENT_IN_OTHER_SOURCE_PATH'
 dup_rows=[{'duplicate_group':dup_groups[sha],'sha256':sha,'occurrences':len(paths),
            'relative_paths':' | '.join(paths)}
             for sha,paths in hashes.items() if sha in dup_groups]
 def write_csv(file,cols,data):
  with (OUTPUT/file).open('w',encoding='utf-8-sig',newline='') as f:
   writer=csv.DictWriter(f,fieldnames=cols,extrasaction='ignore');writer.writeheader();writer.writerows(data)
 write_csv('all-file-inventory.csv',['relative_path','business_directory','extension','size_bytes','sha256'],inventory)
 write_csv('excel-stage-review-queue.csv',DEF_HEADERS,excel)
 write_csv('identical-excel-content-groups.csv',
           ['duplicate_group','sha256','occurrences','relative_paths'],dup_rows)
 project_stats=defaultdict(lambda:{'files':0,'excel':0,'stages':Counter(),'code_set':set()})
 for f in inventory:
  rel=Path(f['relative_path']);parts=rel.parts
  if len(parts)<2:continue
  key=(parts[0],project_group_for(parts))
  project_stats[key]['files']+=1
 for row in excel:
  key=(row['business_directory'],row['project_group'])
  p=project_stats[key];p['excel']+=1;p['stages'][row['working_stage']]+=1
  p['code_set'].update(x for x in row['contract_codes'].split(';') if x)
 group_rows=[{'business_directory':k[0],'project_group':k[1],
              'all_files':v['files'],'excel_files':v['excel'],
              'candidate_contract_codes':';'.join(sorted(v['code_set'])),
              **{f'{s}_count':v['stages'][s] for s in [
                'CONTRACT_ATTACHMENT','BID_SUBMISSION','TENDER_BASE','BID_COMPARISON',
                'QUOTATION','BUDGET','CHANGE','SUPPLEMENT','SETTLEMENT','OTHER']}}
             for k,v in sorted(project_stats.items())]
 write_csv('project-stage-summary.csv',list(group_rows[0]) if group_rows else
           ['business_directory','project_group','all_files','excel_files'],group_rows)
 report={'generated_utc':datetime.now(timezone.utc).isoformat(),
  'source_root':str(ROOT),'read_only_source':True,'file_count':len(files),
  'excel_count':len(excel),'excel_extensions':dict(Counter(x['extension'] for x in excel)),
  'top_directories':dict(Counter(x['business_directory'] for x in excel)),
  'stage_candidates':dict(stage_counts),'excel_unique_contents':len(hashes),
  'excel_identical_hash_groups':len(dup_groups),
  'excel_files_in_identical_hash_groups':sum(len(paths) for sha,paths in hashes.items() if sha in dup_groups),
  'excel_files_with_legacy_registered_sha':sum(bool(x['previous_source_ids']) for x in excel),
  'excel_files_without_legacy_registered_sha':sum(not x['previous_source_ids'] for x in excel),
  'excel_files_with_contract_code_candidates':sum(bool(x['contract_codes']) for x in excel),
  'excel_files_with_no_contract_code':sum(not x['contract_codes'] for x in excel),
  'excel_metadata_readable':sum(x['native_excel_status']=='OOXML_METADATA_READABLE' for x in excel),
  'excel_legacy_xls':sum(x['native_excel_status']=='XLS_LEGACY_NEEDS_READER' for x in excel),
  'excel_unreadable_ooxml':sum(x['native_excel_status'].startswith(('OPEN_ERROR','INVALID','ENCRYPTED')) for x in excel),
  'project_group_count':len(group_rows),'original_source_modified':False,
  'formal_price_records_published':0,
  'output_files':[x.name for x in OUTPUT.glob('*') if x.is_file()],
  'recommendation':'Review project-contract-supplier-stage mapping, then import native Excel as idempotent structured pending candidates with source file SHA and worksheet-row provenance.'}
 report['output_files']=sorted(set(report['output_files']+['inventory-summary.json','pilot_RK-F-GC-2025-077_AC_structure.json']))
 (OUTPUT/'inventory-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
 print('INVENTORY_SUMMARY_ASCII',json.dumps(report,ensure_ascii=True),flush=True)
 print('REPORT_DIR_ASCII',str(OUTPUT).encode('unicode_escape').decode(),flush=True)
if __name__=='__main__':main()

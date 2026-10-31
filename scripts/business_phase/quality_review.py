"""Native cell/formula and existing cross-source observations; no OCR or approval."""
import os,sys,json,re
from pathlib import Path
from collections import Counter,defaultdict
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,ExcelPriceIntake,PriceEvidenceRelation
from scripts.ingest_native_reorganized_excel import iter_workbook,text,number,load_workbook
from backend.ingestion.native_excel_integration import role_columns
OUT=ROOT/'runtime/registry/business-phase'
full=Counter(NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').values_list('source_id',flat=True))
partial=Counter(NativeExcelPartialPriceEvidence.objects.values_list('source_id',flat=True));legacy=Counter(ExcelPriceIntake.objects.values_list('source_sha256',flat=True))
missing=[];categories=Counter()
for source in NativeExcelSource.objects.order_by('relative_path'):
    if full[source.pk] or partial[source.pk] or legacy[source.source_sha256]:continue
    path=Path(source.original_root)/source.relative_path;headers=0;saved_rates=0;quantity_rows=0;nonempty=0;errors=[];examples=[]
    try:
        for sheet,stream,error in iter_workbook(path):
            if error or stream is None:errors.append({'sheet':sheet,'error':error});continue
            active=None
            for rid,values in stream:
                vals=[text(v) for v in values[:100]];roles=role_columns(vals)
                nonempty+=bool(''.join(vals));quantity_rows+=any('工程量' in v or v=='数量' for v in vals)
                if 'rate' in roles:
                    headers+=1
                    if len(roles['rate'])==1:active=roles['rate'][0]
                    continue
                if active is not None and active<len(vals) and number(vals[active]) is not None:
                    saved_rates+=1
                    if len(examples)<8:examples.append({'sheet':sheet,'row':rid,'price_column':active+1,'saved_value':vals[active]})
    except Exception as exc:errors.append({'error':type(exc).__name__})
    category='READ_ERROR_NEEDS_EVIDENCE' if errors else 'BLANK_OR_MINIMAL_TEMPLATE' if nonempty<5 else 'NON_PRICE_OR_SUMMARY_NO_RATE_HEADER' if headers==0 else 'PRICE_TEMPLATE_WITHOUT_SAVED_RATE' if saved_rates==0 else 'EXPLICIT_RATE_NEEDS_MISSING_FIELD_OR_SCOPE_REVIEW'
    categories[category]+=1;missing.append({'source_id':str(source.pk),'path':str(path),'sha256':source.source_sha256,'contract_candidates':source.contract_codes_candidate,'classification':category,'rate_headers':headers,'saved_numeric_rate_cells':saved_rates,'nonempty_rows':nonempty,'examples':examples,'errors':errors,'business_resolved':False})
    if len(missing)%30==0:print('Classified missing-price files:',len(missing),flush=True)
amount=[]
query=NativeExcelPriceCandidate.objects.filter(amount_check='MONEY_MISMATCH_REVIEW').exclude(technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ','COLUMN_ALIGNED_ARITHMETIC']).select_related('source')
for row in query:
    source=row.source;path=Path(source.original_root)/source.relative_path;cells=[];issues=[]
    try:
        if path.suffix.lower()!='.xls':
            from openpyxl import load_workbook as open_book
            formula=open_book(path,data_only=False,read_only=True);cached=open_book(path,data_only=True,read_only=True)
            try:
                raw=formula[row.worksheet];values=cached[row.worksheet]
                for key,col in row.source_columns.items():
                    if not isinstance(col,int) or not 1<=col<=16384:continue
                    cell=raw.cell(row.source_row,col);saved=values.cell(row.source_row,col)
                    cells.append({'role':key,'coordinate':cell.coordinate,'formula_or_literal':str(cell.value) if cell.value is not None else None,'saved_cached_value':str(saved.value) if saved.value is not None else None,'is_formula':cell.data_type=='f'})
            finally:formula.close();cached.close()
        else:issues.append('XLS_FORMULA_EXPRESSION_NOT_AVAILABLE_IN_CURRENT_READER')
    except Exception as exc:issues.append(type(exc).__name__)
    amount.append({'candidate_id':str(row.pk),'path':str(path),'sha256':source.source_sha256,'contract_candidates':source.contract_codes_candidate,'sheet':row.worksheet,'row':row.source_row,
        'name':row.item_name,'original_quantity':row.quantity_raw,'original_unit_price':row.unit_price_raw,'original_amount':row.amount_raw,'recomputed_amount':row.recomputed_amount,'original_columns':row.source_columns,'cells':cells,'issues':issues,'status':'ORIGINAL_VALUES_PRESERVED_BUSINESS_BASIS_PENDING'})
cross=[];native_by_sha=defaultdict(list)
for row in NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').select_related('source'):native_by_sha[row.source.source_sha256].append(row)
def norm(value):return re.sub(r'\s+','',str(value or '')).casefold()
for relation in PriceEvidenceRelation.objects.filter(left_kind='PDF',relation='PDF_EXCEL_CONFLICT'):
    old=ExcelPriceIntake.objects.filter(pk=relation.right_key).first() if relation.right_kind=='EXCEL' else None
    peers=native_by_sha.get(old.source_sha256,[]) if old else []
    matches=[r for r in peers if norm(r.item_name)==norm(old.item_name) and norm(r.unit)==norm(old.unit)] if old else []
    for candidate in relation.basis.get('candidates',[]):
        if candidate.get('kind')!='NATIVE':continue
        fresh=NativeExcelPriceCandidate.objects.filter(pk=candidate['id']).exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').select_related('source').first()
        if fresh and fresh.source.source_sha256==candidate.get('sha') and not any(r.pk==fresh.pk for r in matches):matches.append(fresh)
    cross.append({'relation_id':str(relation.pk),'pdf_key':relation.left_key,'old_excel_key':relation.right_key,'original_basis':relation.basis,
        'trustworthy_native_source_candidates':[{'candidate_id':str(r.pk),'path':r.source.relative_path,'sha256':r.source.source_sha256,'sheet':r.worksheet,'row':r.source_row,'quantity':r.quantity_raw,'unit_price':r.unit_price_raw,'amount':r.amount_raw,'status':r.amount_check} for r in matches[:20]],
        'status':'NEW_NATIVE_ORIGINAL_AVAILABLE_PENDING_HUMAN_BUSINESS_BASIS' if matches else 'KEEP_BOTH_SOURCE_VALUES_PENDING_CONTRACT_REVIEW','business_resolved':False})
result={'technical_only':True,'ocr_executed':False,'original_values_overwritten':False,'missing_sources':{'count':len(missing),'classification_counts':dict(categories),'records':missing},
    'amount_disagreements':{'count':len(amount),'records':amount},'pdf_excel_conflicts':{'count':len(cross),'with_new_native_candidates':sum(bool(x['trustworthy_native_source_candidates']) for x in cross),'records':cross},
    'use_policy':'原生Excel可独立走真实合同、双审和发布，不以旧PDF逐条识别完成为前置；差异保留，禁止自动确权或销项。'}
(OUT/'quality-review.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps({'missing':len(missing),'classification_counts':dict(categories),'amount_differences':len(amount),'pdf_differences':len(cross),'with_new_native_candidates':result['pdf_excel_conflicts']['with_new_native_candidates']},ensure_ascii=False))

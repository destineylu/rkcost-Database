"""Read formula text and cached values, never launch Office or evaluate remote content."""
import os,sys,json,re,hashlib
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench';os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from scripts.ingest_native_reorganized_excel import iter_workbook,text,number,load_workbook
from backend.ingestion.storage import detect_format
OUT=ROOT/'runtime/registry/data-completion-continued'
records=json.loads((ROOT/'runtime/registry/data-completion/pending-structure-classification.json').read_text(encoding='utf-8'))['records']
result=[]
for index,record in enumerate(records,1):
    path=Path(record['path']);assert hashlib.sha256(path.read_bytes()).hexdigest()==record['sha256']
    sheets=[];errors=[];sample=[];price_text=[];numeric=0;nonempty=0;cache={};formulas=[];formula_count=0;uncached=0
    try:
        for sheet,stream,error in iter_workbook(path):
            if error or stream is None:errors.append(str(error));continue
            sheets.append(sheet)
            for rid,values in stream:
                cells=[[i+1,text(v)] for i,v in enumerate(values[:120]) if text(v)]
                if not cells:continue
                nonempty+=1;numeric+=sum(number(v) is not None for _,v in cells)
                if len(sample)<25:sample.append({'sheet':sheet,'row':rid,'cells':cells[:25]})
                if rid<=150:
                    for col,v in cells:
                        if len(v)<160 and any(term in re.sub(r'\s','',v) for term in ['单价','价格','报价','市场价','材料费','人工费','金额','费用']):
                            if len(price_text)<50:price_text.append({'sheet':sheet,'row':rid,'column':col,'text':v})
                cache.update({(sheet,rid,i+1):v for i,v in enumerate(values[:120]) if v is not None})
        if path.suffix.lower() in ('.xlsx','.xlsm'):
            book=load_workbook(path,read_only=True,data_only=False,keep_links=False)
            try:
                for sheet in book:
                    for row in sheet.iter_rows(max_row=min(sheet.max_row or 35000,35000),max_col=min(sheet.max_column or 120,120)):
                        for cell in row:
                            if cell.data_type=='f':
                                formula_count+=1;cached=cache.get((sheet.title,cell.row,cell.column))
                                if cached is None or isinstance(cached,str) and cached.startswith('#'):uncached+=1
                                if len(formulas)<30:formulas.append({'sheet':sheet.title,'cell':cell.coordinate,'formula':str(cell.value),'cached':text(cached)})
            finally:book.close()
    except Exception as exc:errors.append(type(exc).__name__+':'+str(exc)[:120])
    result.append({'sha256':record['sha256'],'path':record['path'],'initial_classification':record['classification'],'sheets':sheets,
        'nonempty_rows':nonempty,'numeric_cells':numeric,'leading_rows':sample,'pricing_text':price_text,'formula_count':formula_count,
        'missing_formula_cache_count':uncached,'formula_examples':formulas,'errors':errors})
    if index%40==0:print('probed',index,flush=True)
(OUT/'remaining-deep-probe.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
summary={'files':len(result),'with_formulas':sum(r['formula_count']>0 for r in result),'with_missing_formula_cache':sum(r['missing_formula_cache_count']>0 for r in result),'errors':sum(bool(r['errors']) for r in result)}
(OUT/'probe-summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps(summary))

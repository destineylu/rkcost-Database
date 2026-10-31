"""Targeted native-cell classification only; no OCR or invented price columns."""
import os,sys,json,re
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench';os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from scripts.ingest_native_reorganized_excel import iter_workbook,text,number
from backend.ingestion.native_excel_integration import ROLES,norm
OUT=ROOT/'runtime/registry/data-completion';rows=json.loads((OUT/'main-coverage.json').read_text(encoding='utf-8'))
pending={r['sha256']:r for r in rows if r['technical_status']=='REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW'}
rate_labels={norm(x) for x in ROLES['rate']};name_labels={norm(x) for x in ROLES['name']};results=[]
for index,row in enumerate(pending.values(),1):
    sheets=[];clues=[];headers=[];read_errors=[];read=0;numeric_rate=0;known_headers=0;any_content=False
    try:
        for sheet,stream,error in iter_workbook(Path(row['path'])):
            if error or stream is None:read_errors.append({'sheet':sheet,'error':str(error)});continue
            sheets.append(sheet);ratecols=set()
            for rid,values in stream:
                read+=1;values=[text(x) for x in values[:120]]
                if any(values):any_content=True
                found=[i for i,value in enumerate(values) if norm(value) in rate_labels]
                if found:
                    ratecols.update(found);known_headers+=1
                    if len(headers)<12:headers.append({'sheet':sheet,'row':rid,'rate_columns':[x+1 for x in found],
                        'header_cells':[[i+1,v] for i,v in enumerate(values) if v][:30]})
                    continue
                for col in ratecols:
                    if col<len(values) and number(values[col]) is not None:
                        value=number(values[col])
                        if value!=0:
                            numeric_rate+=1
                            if len(clues)<20:clues.append({'sheet':sheet,'row':rid,'column':col+1,'raw_value':values[col],
                                'row_text':' | '.join(v for v in values[:8] if v)[:500],'warning':'单价列下数值线索，归属/行义仍待核，不自动视为可靠价格'})
        if read_errors:classification='READ_ERROR_REVIEW'
        elif not any_content:classification='EMPTY_WORKBOOK'
        elif known_headers and numeric_rate:classification='EXPLICIT_RATE_NUMERIC_CLUES_NEED_STRUCTURE_REVIEW'
        elif known_headers:classification='RATE_HEADER_WITHOUT_NONZERO_SAVED_RATE_TEMPLATE_OR_ZERO_REVIEW'
        else:classification='NO_RECOGNIZED_UNIT_RATE_HEADER_NONPRICE_OR_LAYOUT_REVIEW'
    except Exception as exc:classification='READ_ERROR_REVIEW';read_errors.append({'error_type':type(exc).__name__})
    results.append({'sha256':row['sha256'],'path':row['path'],'classification':classification,'sheets':sheets,'rows_read':read,
        'headers':headers,'numeric_rate_clue_count':numeric_rate,'numeric_rate_clues':clues,'read_errors':read_errors,'price_approved':False})
    if index%25==0:print('classified',index,dict(Counter(r['classification'] for r in results)),flush=True)
bysha={r['sha256']:r for r in results}
for row in rows:
    if row['sha256'] in bysha:
        item=bysha[row['sha256']];row['pending_classification']=item['classification'];row['numeric_rate_clue_count']=item['numeric_rate_clue_count']
(OUT/'main-coverage.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
summary={'targeted_pending_unique_contents':len(results),'counts':dict(Counter(r['classification'] for r in results)),
    'numeric_rate_clues':sum(r['numeric_rate_clue_count'] for r in results),'records':results,'business_approved':False,'new_price_rows_written':0,'ocr_executed':False}
(OUT/'pending-structure-classification.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in summary.items() if k!='records'}),flush=True)

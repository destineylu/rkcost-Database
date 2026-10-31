"""Read-only QA using bundled openpyxl/python-docx; no workbook/document authoring.

Produces an independent semantic baseline without importing the production parser.
"""
import datetime
import importlib.metadata
import json
from pathlib import Path
import sys
import openpyxl
from openpyxl.utils.datetime import to_excel
from docx import Document

ROOT = Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
manifest = json.loads((ROOT/'data/parsers/pilot-manifest.json').read_text(encoding='utf8'))
result = {'libraries':{n:importlib.metadata.version(n) for n in ['openpyxl','python-docx']},'sources':{}}
for record in manifest['records']:
    path = ROOT/'runtime/registry/evidence/objects'/record['sha256'][:2]/record['sha256']
    if record['extension'] == '.xlsx':
        with path.open('rb') as stream: book = openpyxl.load_workbook(stream,data_only=True,read_only=False)
        try:
            sheets=[]
            for sheet in book:
                values={}
                for row in sheet:
                    for cell in row:
                        if cell.value is None:continue
                        val=cell.value
                        if isinstance(val,bool):kind='boolean'
                        elif isinstance(val,(int,float)):kind='number';val=str(val)
                        elif isinstance(val,(datetime.datetime,datetime.date,datetime.time)):
                            kind='date_serial';val=str(to_excel(val,epoch=book.epoch))
                        else:kind='error' if cell.data_type=='e' else 'string'
                        values[cell.coordinate]={'value':val,'kind':kind,'number_format':cell.number_format}
                sheets.append({'name':sheet.title,'state':sheet.sheet_state,'cells':values,
                               'merged_ranges':[str(r) for r in sheet.merged_cells]})
            result['sources'][record['id']]={'sheets':sheets}
        finally:book.close()
    elif record['extension']=='.docx':
        with path.open('rb') as stream:doc=Document(stream)
        # Native contract body paragraphs are compared in logical order; table
        # structure/merges are separately checked by explicit XML fixtures.
        result['sources'][record['id']]={'body_paragraphs':[p.text for p in doc.paragraphs]}
target=ROOT/'docs/parsers/reader-baseline.json'
target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({'independent_native_sources':len(result['sources']),'libraries':result['libraries']}))

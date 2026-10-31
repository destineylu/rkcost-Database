"""Extract every supported archive member to evidence copies, never save originals."""
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'tmp/analysis/deps'))
import xlrd
import openpyxl
import pypdfium2 as pdfium
from docx import Document
from pypdf import PdfReader

sys.stdout.reconfigure(encoding='utf-8')
MANIFEST=ROOT/'docs/data/archive-members.json'
records=json.loads(MANIFEST.read_text(encoding='utf-8'))
if any(r.get('business_approved') or r.get('reviewer_1') or r.get('reviewer_2') for r in records):
    raise ValueError('Human review present; extraction must use a new version')
OUT=ROOT/'tmp/pilot-sources/extracts'
OUT.mkdir(parents=True,exist_ok=True)

def dump(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str)+'\n',encoding='utf-8')

for record in records:
    if record['kind']=='directory':continue
    source=ROOT/record['copy_path'];source_id=record['member_id']
    assert hashlib.sha256(source.read_bytes()).hexdigest()==record['sha256']
    ext=source.suffix.lower();lines=[];body={'member_id':source_id,'source_sha256':record['sha256'],'business_approved':False}
    if ext=='.xlsx':
        formulas=openpyxl.load_workbook(source,read_only=False,data_only=False)
        cached=openpyxl.load_workbook(source,read_only=True,data_only=True)
        body['worksheets']=[]
        for sheet in formulas:
            info={'name':sheet.title,'state':sheet.sheet_state,'rows':sheet.max_row,'cols':sheet.max_column,
                  'embedded_image_count':len(sheet._images),'cells':[]}
            lines.append('SHEET '+sheet.title)
            for row in sheet.iter_rows():
                text=[]
                for cell in row:
                    if cell.value is None:continue
                    saved=cached[sheet.title][cell.coordinate].value
                    info['cells'].append({'coordinate':cell.coordinate,'raw_value':cell.value,'cached_value':saved,
                                          'formula':cell.value if cell.data_type=='f' else None,
                                          'number_format':cell.number_format})
                    text.append(cell.coordinate+'='+str(cell.value)+(f' [cached={saved}]' if cell.data_type=='f' else ''))
                if text:lines.append(' | '.join(text))
            body['worksheets'].append(info)
        formulas.close();cached.close()
        body['status']='all_cells_extracted_not_business_reviewed'
    elif ext=='.xls':
        workbook=xlrd.open_workbook(source,formatting_info=True)
        body['worksheets']=[]
        for sheet in workbook.sheets():
            info={'name':sheet.name,'rows':sheet.nrows,'cols':sheet.ncols,'cells':[],
                  'formula_coverage':'saved_results_only','graphics_coverage':'not_extracted'}
            lines.append('SHEET '+sheet.name)
            for row in range(sheet.nrows):
                text=[]
                for col in range(sheet.ncols):
                    cell=sheet.cell(row,col)
                    if cell.value=='':continue
                    coordinate=openpyxl.utils.get_column_letter(col+1)+str(row+1)
                    info['cells'].append({'coordinate':coordinate,'saved_value':cell.value,'cell_type':cell.ctype})
                    text.append(coordinate+'='+str(cell.value))
                if text:lines.append(' | '.join(text))
            body['worksheets'].append(info)
        workbook.release_resources()
        body['status']='all_saved_cell_values_extracted; formula_and_graphics_not_reviewed'
    elif ext=='.pdf':
        reader=PdfReader(source);body['pages']=[]
        document=pdfium.PdfDocument(source)
        for index,page in enumerate(reader.pages):
            text=page.extract_text() or ''
            image_path=ROOT/f'tmp/pilot-sources/ocr-images/{source_id}-p{index+1:02}.png'
            image_path.parent.mkdir(parents=True,exist_ok=True)
            rendered_page=document[index]
            bitmap=rendered_page.render(scale=min(3,2500/max(rendered_page.get_size())))
            bitmap.to_pil().save(image_path);bitmap.close();rendered_page.close()
            body['pages'].append({'page':index+1,'text':text,'image':image_path.relative_to(ROOT).as_posix()})
            lines.extend([f'PAGE {index+1}',text])
        document.close()
        body['status']='all_pages_text_and_images_extracted_not_business_reviewed'
    elif ext in ('.doc','.docx'):
        if zipfile.is_zipfile(source):
            document=Document(source)
            for number,block in enumerate(document.element.body):
                text=''.join(element.text for element in block.iter() if element.tag.endswith('}t') and element.text)
                if text:lines.append(f'B{number}: '+text)
            body['actual_format']='docx'
        else:
            env={**os.environ,'ANTIWORDHOME':'C:/Program Files/Git/mingw64/share/antiword'}
            result=subprocess.run(['C:/Program Files/Git/mingw64/bin/antiword.exe','-m','UTF-8.txt',str(source)],capture_output=True,env=env,timeout=45)
            if result.returncode:
                body['actual_format']='compound_document_unconfirmed_legacy_word_variant'
                body['extraction_error']=result.stderr.decode('utf-8',errors='replace').strip()
                body['status']='conversion_required; body_not_claimed_read'
            else:
                lines=result.stdout.decode('utf-8').splitlines();body['actual_format']='legacy_doc'
        body.setdefault('status','body_text_extracted; signatures_graphics_not_reviewed')
    else:
        body['status']='native_export_required; not_claimed_read'
    dump(OUT/(source_id+'.json'),body)
    (OUT/(source_id+'.txt')).write_text('\n'.join(lines),encoding='utf-8')
    record.update(body_extract_path=(OUT/(source_id+'.json')).relative_to(ROOT).as_posix(),
                  body_text_path=(OUT/(source_id+'.txt')).relative_to(ROOT).as_posix(),body_extraction_status=body['status'])
    assert hashlib.sha256(source.read_bytes()).hexdigest()==record['sha256']
    print(source_id,body['status'],len(lines),flush=True)
dump(MANIFEST,records)

"""Isolated real/synthetic visual evidence. No live DB or authentication configuration."""
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import time

os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_web_test')
import django
django.setup()
from django.conf import settings
settings.OFFICE_PREVIEW_ROOT='/office-jobs'
settings.OFFICE_PREVIEW_WAIT_SECONDS=110
from backend.workbench.document_render import render_image
from backend.workbench.office_preview import converted

ROOT=Path('/acceptance');SAMPLES=ROOT/'samples';EVIDENCE=ROOT/'evidence'
checks=[]
def check(name,passed,**details):
    checks.append({'name':name,'passed':bool(passed),**details})
    print(json.dumps(checks[-1],ensure_ascii=False),flush=True)

spec=importlib.util.spec_from_file_location('old_render',str(ROOT/'old_document_render.py'))
old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
for name in ['real-0.xlsx','real-5.docx','b-standard.doc']:
    p=SAMPLES/name
    if not p.exists():continue
    try:
        stream,total=old.render_image(p,1,'ISOLATED BEFORE')
        (EVIDENCE/(name+'-before.png')).write_bytes(stream.read())
        check('baseline '+name,True,pages=total)
    except Exception:
        check('baseline '+name,False)

files=[p for p in sorted(SAMPLES.iterdir()) if p.suffix in ('.xls','.xlsx','.doc','.docx')]
for p in files:
    started=time.monotonic();sha=hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
    expected_failure=p.name in ('synthetic-missing-cache.xlsx','synthetic-corrupt.docx','synthetic-external.docx',
        'synthetic-encrypted.docx','synthetic-overpages.docx','synthetic-oversized.doc')
    try:
        pdf,meta=converted(p)
        selected={1}
        if p.name=='real-0.xlsx':
            selected.update(s['first_page'] for s in meta['sheets'][::6])
        elif p.name=='synthetic-layout.xlsx':
            selected.update(s['first_page'] for s in meta['sheets'])
        elif p.name=='b-standard.doc':
            selected.update(range(1,meta['pages']+1))
        elif p.name=='real-5.docx':
            selected.add(meta['pages'])
        for page in sorted(selected):
            stream,total=render_image(p,page,'ISOLATED PREVIEW · user-A')
            (EVIDENCE/(p.name+'-after-'+str(page)+'.png')).write_bytes(stream.read())
        check('convert '+p.name,not expected_failure,pages=meta['pages'],sheets=meta['sheets'],
              seconds=round(time.monotonic()-started,3),formula_cached_values_frozen=meta.get('formula_cached_values_frozen',0),
              warnings=meta['warnings'])
        if p.name=='synthetic-layout.xlsx':
            import pypdfium2
            doc=pypdfium2.PdfDocument(str(pdf));page=meta['sheets'][-1]['first_page']-1
            text=doc[page].get_textpage().get_text_range();doc.close()
            check('stale formula cache kept rather than recalculated', '999' in text)
            check('styled empty tail trimmed',meta['pages']<12)
        if p.name=='real-0.xlsx':
            check('target summary remains one page',meta['sheets'][0]['last_page']==1)
        if p.name=='synthetic-nested.docx':
            import pypdfium2
            doc=pypdfium2.PdfDocument(str(pdf));text=doc[0].get_textpage().get_text_range();doc.close()
            check('Word header footer and nested table retained',all(w in text for w in ['页眉','页脚','嵌套内容']))
    except Exception as exc:
        check('convert '+p.name,expected_failure,error=str(exc),seconds=round(time.monotonic()-started,3))
    check('source bytes unchanged '+p.name,sha==hashlib.file_digest(p.open('rb'),'sha256').hexdigest())

def concurrent_preview(index):
    started=time.monotonic();s,n=render_image(SAMPLES/'real-0.xlsx',1,'ISOLATED user-'+str(index))
    return hashlib.sha256(s.read()).hexdigest(),round(time.monotonic()-started,3)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    values=list(pool.map(concurrent_preview,range(4)))
check('four concurrent users get distinct watermarks',len({v[0] for v in values})==4,seconds=[v[1] for v in values])
for p in SAMPLES.iterdir():
    if p.suffix.lower() in ('.png','.pdf'):
        stream,total=render_image(p,1,'ISOLATED PDF/image regression')
        check('PDF/image regression '+p.name,stream.read().startswith(b'\x89PNG'),pages=total)

(EVIDENCE/'acceptance.json').write_text(json.dumps({'checks':checks,'passed':all(c['passed'] for c in checks)},ensure_ascii=False,indent=2))

"""V21 independent rendering of 13 original machine-OCR error pages and source integrity diagnosis."""
import csv,json,hashlib,collections,os
from pathlib import Path
from datetime import datetime,timezone
import pymupdf
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
SRC=BASE/'v16-row-candidate-triage/V16-13-ORIGINAL-OCR-ERROR-PAGE-TRIAGE.csv'
OUT=BASE/'v21-error-page-independent-rendering';OUT.mkdir(parents=True,exist_ok=True)
def hashfile(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def main():
 with SRC.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
 assert len(rows)==13
 images=[];counts=collections.Counter()
 for r in rows:
  path=ROOT/r['source_pdf_path'];sha=r['source_sha256'];number=int(r['page'])
  status='NOT_CHECKED';png='';pagechars=-1;images_count=-1;err=''
  try:
   assert path.is_file()
   if hashfile(path)!=sha:raise RuntimeError('Original source SHA mismatched')
   doc=pymupdf.open(path)
   if not(1<=number<=len(doc)):raise ValueError('Missing source page')
   pg=doc[number-1];pagechars=len(pg.get_text('text'));images_count=len(pg.get_images())
   pix=pg.get_pixmap(matrix=pymupdf.Matrix(1.15,1.15),alpha=False)
   target=OUT/'source-page-renders'/(sha[:20]+'-p'+f'{number:05d}'+'.png')
   target.parent.mkdir(parents=True,exist_ok=True)
   tmp=target.with_suffix('.tmp.png');pix.save(tmp);os.replace(tmp,target)
   png=str(target);status='SOURCE_PAGE_HASH_ATTESTED_AND_RENDERED'
   doc.close()
  except Exception as e:status='BLOCKED_SOURCE_PAGE';err=type(e).__name__+': '+str(e)[:160]
  counts[status]+=1
  images.append(dict(source_id=r['source_id'],source_sha256=sha,page=number,source_pdf_path=r['source_pdf_path'],
   original_ocr_status=r['original_ocr_status'],V16_page_type_guess=r['category'],
   independent_source_page_image=png,source_render_status=status,native_text_chars=pagechars,
   embedded_images=images_count,error=err,confirmed_nonprice=False,price_row_recall_verified=False))
 with (OUT/'V21-13-SOURCE-ERROR-PAGE-RENDER-REGISTER.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(images[0]));w.writeheader();w.writerows(images)
 result=dict(utc=datetime.now(timezone.utc).isoformat(),machine_error_pages=13,source_image_status=dict(counts),
  source_truth_confirmed=0,confirmed_nonprice_pages=0,registry_unchanged=True)
 (OUT/'V21-ERROR-PAGE-RENDER-SUMMARY.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

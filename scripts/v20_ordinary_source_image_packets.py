"""Build original-source image strips for 837 unresolved ordinary details without running OCR."""
import csv,sqlite3,json,hashlib,os,collections
from pathlib import Path
from datetime import datetime,timezone
from PIL import Image,ImageDraw
import pymupdf
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V16=BASE/'v16-full-source-acceptance'
INPUT=V16/'v20-ordinary-row-exception-audit/V20-837-ORDINARY-PRICE-EXCEPTION-QUEUE.csv'
OUT=V16/'v20-ordinary-source-image-packets';OUT.mkdir(parents=True,exist_ok=True)
def read(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def hashfile(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for v in iter(lambda:f.read(1024*1024),b''):h.update(v)
 return h.hexdigest()
def run():
 target=read(INPUT);assert len(target)==837
 conn=sqlite3.connect(f'file:{(BASE/"machine-drafts.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 wanted={x['draft_id'] for x in target}
 evidence={x[0]:dict(source_sha=x[1],page=int(x[2]),data=json.loads(x[3] or '{}')) for x in conn.execute('SELECT draft_id,source_sha256,page_number,evidence_json FROM machine_row_drafts') if x[0] in wanted}
 sources={x[0]:x[1] for x in conn.execute('SELECT sha,source_path FROM source_documents')}
 conn.close()
 cache={};images={};results=[];counts=collections.Counter()
 for record in target:
  did=record['draft_id'];e=evidence[did];sha=e['source_sha'];page=e['page'];j=e['data'];typ=j.get('source_type')
  outdir=OUT/'row-strips'/sha[:18]/('p%05d'%page);outdir.mkdir(parents=True,exist_ok=True)
  path=outdir/(hashlib.sha256(did.encode()).hexdigest()[:20]+'.png')
  status='DONE' if path.exists() else 'MISSING_SOURCE';source_status='NOT_CHECKED';err=''
  try:
   b=j.get('row_bbox')
   if not isinstance(b,list) or len(b)!=4 or float(b[2])<=float(b[0]) or float(b[3])<=float(b[1]):raise ValueError('bad bbox')
   if not path.exists():
    if typ=='OCR':
     img=Path(j.get('image_path') or '')
     if not img.is_file():raise FileNotFoundError('missing OCR raster')
     expected=j.get('image_sha256') or ''
     actual=cache.setdefault(('image',str(img)),hashfile(img))
     if expected and expected.lower()!=actual.lower():raise ValueError('OCR source image digest differs')
     with Image.open(img) as im:
      w,h=im.size
      l=max(0,int(float(b[0])-35));r=min(w,int(float(b[2])+35))
      t=max(0,int(float(b[1])-25));bottom=min(h,int(float(b[3])+25))
      assert r>l and bottom>t
      clip=im.crop((l,t,r,bottom)).convert('RGB')
     source_status='SOURCE_RASTER_SHA_MATCH' if expected else 'SOURCE_RASTER_PRESENT_NO_DIGEST'
    else:
     relative=sources.get(sha,'')
     pdf=ROOT/relative
     if not pdf.is_file():raise FileNotFoundError('native source PDF missing')
     digest=cache.setdefault(('pdf',sha),hashfile(pdf))
     if digest.lower()!=sha.lower():raise ValueError('native original PDF digest differs')
     doc=pymupdf.open(pdf)
     if page<1 or page>len(doc):raise ValueError('source PDF page missing')
     pg=doc[page-1];bb=pymupdf.Rect(*[float(v) for v in b])
     bound=pg.rect; bb=pymupdf.Rect(max(0,bb.x0-16),max(0,bb.y0-10),min(bound.x1,bb.x1+16),min(bound.y1,bb.y1+10))
     if bb.is_empty:raise ValueError('native row outside page')
     pix=pg.get_pixmap(matrix=pymupdf.Matrix(2,2),clip=bb,alpha=False)
     clip=Image.frombytes('RGB',(pix.width,pix.height),pix.samples);doc.close()
     source_status='SOURCE_PDF_SHA_MATCH'
    temp=path.with_suffix('.tmp.png');clip.save(temp,format='PNG',optimize=True);os.replace(temp,path)
   else:source_status='EXISTING_PACKET'
   status='DONE'
  except Exception as x:status='BLOCKED';err=type(x).__name__+': '+str(x)[:120]
  counts[(typ,status)]+=1
  results.append(dict(draft_id=did,source_id=record['source_id'],page=page,source_sha256=sha,kind=typ,
    row_image=str(path) if status=='DONE' else '',source_integrity=source_status,status=status,error=err,
    classification=record['classification'],source_truth_verified=False,can_publish=False))
 with (OUT/'V20-837-ORIGINAL-ROW-IMAGE-EVIDENCE.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(results[0]));w.writeheader();w.writerows(results)
 summary=dict(utc=datetime.now(timezone.utc).isoformat(),target_rows=837,status={str(k):v for k,v in counts.items()},
  existing_or_created_images=sum(x['status']=='DONE' for x in results),missing_images=sum(x['status']!='DONE' for x in results),
  source_truth_verified=0,original_pdf_unchanged=True,registry_unchanged=True)
 (OUT/'V20-SOURCE-IMAGE-PACKETS-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':run()

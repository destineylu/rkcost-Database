"""V38: independent source-PDF re-render comparison for remaining 245 critical pages.

202 prior saved independent V16 raster images are available; for absent saved
rasters, record evidence gap explicitly, never fabricate pixel validation.
"""
from pathlib import Path
from datetime import datetime,timezone
from PIL import Image,ImageOps
from collections import Counter
import numpy as np
import sqlite3,json,pymupdf,hashlib
ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
RASTERS=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/re-rendered-source-pages'
def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as src:
  for buf in iter(lambda:src.read(4*1024*1024),b''):h.update(buf)
 return h.hexdigest()
def main():
 c=sqlite3.connect(DB)
 path=dict(c.execute('SELECT source_sha256,source_file FROM record_quality'))
 rows=list(c.execute("SELECT source_sha256,page,page_recall_action FROM v31_page_review_packets WHERE page_recall_action IN ('B_FIELD_NUMERIC_CONFLICT','C_PRICE_COLUMN_OR_VENDOR_SCOPE') ORDER BY source_sha256,page"))
 assert len(rows)==245
 valid={r[0] for r in c.execute('SELECT source_sha256 FROM v34_critical_source_provenance WHERE pdf_full_sha_valid=1')}
 c.executescript("""CREATE TABLE IF NOT EXISTS v38_other_critical_visual(
  source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,legacy_cached_raster_exists INTEGER NOT NULL,
  saved_raster_sha256 TEXT NOT NULL,original_pdf_sha_checked INTEGER NOT NULL CHECK(original_pdf_sha_checked=1),
  pixel_mae REAL,pixel_p95 REAL,visual_outcome TEXT NOT NULL,
  accepted_historical_price INTEGER NOT NULL CHECK(accepted_historical_price=0),
  PRIMARY KEY(source_sha256,page));""")
 outcomes=Counter();old_sha=None;document=None;new=0
 try:
  c.execute('BEGIN IMMEDIATE')
  for sha_,page,kind in rows:
   if sha_ not in valid:raise RuntimeError('Original source PDF SHA was not freshly validated')
   if sha_!=old_sha:
    if document:document.close()
    old_sha=sha_;document=pymupdf.open(path[sha_])
   raster=RASTERS/f'{sha_[:24]}-p{int(page):05d}-v16.jpg'
   if raster.exists():
    rasterhash=sha(raster)
    with Image.open(raster) as im:
     g=ImageOps.grayscale(im)
     docpage=document[page-1]
     scaleX=g.width/docpage.rect.width
     scaleY=g.height/docpage.rect.height
     if not (1.95<=scaleX<=2.05 and 1.95<=scaleY<=2.05):
      outcome='SAVED_RASTER_SCALE_INCONSISTENT_WITH_SOURCE_PDF';mae=999.0;p95=999.0
     else:
      pix=docpage.get_pixmap(matrix=pymupdf.Matrix(2,2),colorspace=pymupdf.csGRAY,alpha=False)
      fresh=Image.frombytes('L',(pix.width,pix.height),pix.samples)
      size=(316,224) if g.width>g.height else (224,316)
      delta=np.abs(np.asarray(g.resize(size),dtype=np.int16)-np.asarray(fresh.resize(size),dtype=np.int16))
      mae=float(delta.mean());p95=float(np.percentile(delta,95))
      outcome='VISUAL_RE_RENDER_SIMILARITY_SUPPORTED' if mae<=3 and p95<=12 else 'SAVED_RASTER_IMAGE_MISMATCH_NEEDS_REVIEW'
    available=1
   else:
    outcome='NO_PRIOR_INDEPENDENT_RASTER_FOR_COMPARISON'
    rasterhash='';mae=None;p95=None;available=0
   values=(sha_,page,available,rasterhash,1,round(mae,4) if mae is not None else None,round(p95,4) if p95 is not None else None,outcome,0)
   old=c.execute('SELECT * FROM v38_other_critical_visual WHERE source_sha256=? AND page=?',(sha_,page)).fetchone()
   if old:
    if tuple(old)!=values:raise RuntimeError('Saved visual evidence unexpectedly changed')
   else:c.execute('INSERT INTO v38_other_critical_visual VALUES('+','.join('?' for _ in values)+')',values);new+=1
   outcomes[outcome]+=1
  c.commit()
 finally:
  if document:document.close()
 assert c.execute('SELECT count(*) FROM v38_other_critical_visual').fetchone()[0]==245
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 report={'utc':datetime.now(timezone.utc).isoformat(),'source_pages_checked':245,
   'new_rows':new,'visual_outcomes':dict(outcomes),
   'note':'Source JPEG hashes and independently re-rendered PDF pixels compared. Missing previously saved raster means no two-image validation, not a failure of the PDF.',
   'historical_price_approvals':0}
 (DB.parent/'V38-REMAINING-PRIORITY-IMAGE-AUDIT.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));c.close()
if __name__=='__main__':main()

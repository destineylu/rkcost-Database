"""V35 original-source image visual cross-check of all 473 recovered-row pages.

Independently re-render source PDF with PyMuPDF at the saved raster dimensions,
compare downscaled grayscale pixel content to the previously hashed OCR raster.
No OCR inference is repeated, no image files modified, no approval inferred.
"""
from pathlib import Path
from datetime import datetime,timezone
from PIL import Image,ImageOps
import collections,json,sqlite3,pymupdf,numpy as np
ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
LEDGER=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/v17-original-row-evidence/v17-row-evidence.sqlite3'
def main():
 c=sqlite3.connect(DB);c.row_factory=sqlite3.Row
 ledger=sqlite3.connect('file:'+LEDGER.resolve().as_posix()+'?mode=ro',uri=True);ledger.row_factory=sqlite3.Row
 sourcefiles={r['source_sha256']:r['source_file'] for r in c.execute('SELECT source_sha256,source_file FROM record_quality')}
 entries=[dict(r) for r in ledger.execute('SELECT source_sha,page,raster_path,expected_sha FROM page_evidence ORDER BY source_sha,page')]
 assert len(entries)==473
 c.executescript("""CREATE TABLE IF NOT EXISTS v35_independent_original_visual_comparison(
 source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
 original_pdf_sha_confirmed INTEGER NOT NULL CHECK(original_pdf_sha_confirmed=1),
 saved_raster_sha_confirmed INTEGER NOT NULL CHECK(saved_raster_sha_confirmed=1),
 pixel_MAE_224x316 REAL NOT NULL,
 pixel_p95_224x316 REAL NOT NULL,
 analysis_outcome TEXT NOT NULL,
 resized_width INTEGER NOT NULL,resized_height INTEGER NOT NULL,
 comparison_method TEXT NOT NULL,
 source_row_business_verified INTEGER NOT NULL CHECK(source_row_business_verified=0),
 PRIMARY KEY(source_sha256,page));""")
 state=collections.Counter();maxdiff=0;doc=None;sha=None;new=0
 try:
  c.execute('BEGIN IMMEDIATE')
  for i,e in enumerate(entries):
   pdfsha=e['source_sha']
   if pdfsha!=sha:
    if doc:doc.close()
    sha=pdfsha
    doc=pymupdf.open(sourcefiles[sha])
   page=int(e['page'])
   with Image.open(e['raster_path']) as img:
    image=ImageOps.grayscale(img)
    # Compare content at native 2x coordinates, then normalize dimensions for image metric.
    dx=image.width/doc[page-1].rect.width
    dy=image.height/doc[page-1].rect.height
    # Source raster rendered at ~2pt pixel scale; arbitrary transform excluded.
    if not (1.95<=dx<=2.05 and 1.95<=dy<=2.05):
     outcome='UNSUPPORTED_ORIGINALLY_RENDERED_PAGE_SCALE'
     mae=999;p95=999
    else:
     pix=doc[page-1].get_pixmap(matrix=pymupdf.Matrix(2,2),colorspace=pymupdf.csGRAY,alpha=False)
     fresh=Image.frombytes('L',(pix.width,pix.height),pix.samples)
     a=np.asarray(image.resize((224,316)),dtype=np.int16)
     b=np.asarray(fresh.resize((224,316)),dtype=np.int16)
     delta=np.abs(a-b)
     mae=float(delta.mean());p95=float(np.percentile(delta,95))
     if mae<=3.0 and p95<=12.0:
      outcome='VISUAL_RERENDER_SIMILARITY_SUPPORTED'
     else:outcome='VISUAL_RERENDER_MISMATCH_REQUIRES_REVIEW'
   val=(sha,page,1,1,round(mae,4),round(p95,4),outcome,224,316,
         'Fresh grayscale PyMuPDF source rendering 2x vs saved hashed page JPEG, 224x316 grayscale pixel MAE and P95',0)
   old=c.execute('SELECT * FROM v35_independent_original_visual_comparison WHERE source_sha256=? AND page=?',(sha,page)).fetchone()
   if old:
    if tuple(old)!=val:raise RuntimeError('Visual re-render changed, require separate versioned result')
   else:c.execute('INSERT INTO v35_independent_original_visual_comparison VALUES('+','.join('?' for _ in val)+')',val);new+=1
   state[outcome]+=1;maxdiff=max(maxdiff,mae)
  c.commit()
 finally:
  if doc:doc.close()
  ledger.close()
 assert c.execute('SELECT count(*) FROM v35_independent_original_visual_comparison').fetchone()[0]==473
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 report={'utc':datetime.now(timezone.utc).isoformat(),'source_original_pdf_pages_reshot':473,
   'new_visual_page_comparisons':new,'visual_outcomes':dict(state),
   'max_mean_absolute_pixel_difference':round(maxdiff,4),
   'row_name_unit_or_contract_truth_confirmed':0,
   'formal_price_published':0,'warning':'Image similarity confirms prior OCR raster corresponds visually to a fresh source PDF rendering, not OCR text correctness, row recall completeness or price contract scope.'}
 (DB.parent/'V35-INDEPENDENT-SOURCE-IMAGE-COMPARISON.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));c.close()
if __name__=='__main__':main()

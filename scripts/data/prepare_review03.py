"""T02-B render missing readable pilot PDFs and focused high-resolution evidence crops."""
from pathlib import Path
import csv,hashlib,json,sys
import pypdfium2 as pf
from PIL import Image

ROOT=Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
inventory={r['id']:r for r in json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf8'))}
pilot=list(csv.DictReader((ROOT/'docs/data/pilot-file-register.csv').open(encoding='utf-8-sig')))
OUT=ROOT/'tmp/review03'
(OUT/'images').mkdir(parents=True,exist_ok=True)
manifest=[];seen={}
for r in pilot:
    if r['extension']!='.pdf' or r['pilot_pack']=='related-separate-floor-demolition':continue
    sid=r['source_id'];record=inventory[sid]
    path=ROOT/record['path']
    assert hashlib.sha256(path.read_bytes()).hexdigest()==record['sha256']
    if r['sha256'] in seen:
        manifest.append({'source_id':sid,'identical_to':seen[r['sha256']],'sha256':r['sha256'],'pages':record['pages']});continue
    seen[r['sha256']]=sid
    document=pf.PdfDocument(path)
    for index in range(len(document)):
        existing=ROOT/f'tmp/gold/ocr-images/{sid}-p{index+1:02}.png'
        target=OUT/f'images/{sid}-p{index+1:02}.png'
        if existing.exists():image_path=existing
        else:
            p=document[index];bm=p.render(scale=min(3,2500/max(p.get_size())))
            bm.to_pil().save(target);bm.close();p.close();image_path=target
        manifest.append({'source_id':sid,'page':index+1,'sha256':r['sha256'],'image':image_path.relative_to(ROOT).as_posix()})
    document.close();print(sid,record['pages'],flush=True)
# Render, crop only for reading; no reconstruction of obscured source numbers.
for sid,pages in [('F2047',[18,19,20]),('F3529',[5,6,7])]:
    document=pf.PdfDocument(ROOT/inventory[sid]['path'])
    for page in pages:
        p=document[page-1];bm=p.render(scale=5);im=bm.to_pil()
        # Focus on all price and component columns in these pages.
        rect=(int(im.width*.35),int(im.height*.38),int(im.width*.83),int(im.height*.65))
        crop=im.crop(rect);target=OUT/f'{sid}-p{page:02}-price-focus.png';crop.save(target)
        manifest.append({'source_id':sid,'page':page,'sha256':inventory[sid]['sha256'],'image':target.relative_to(ROOT).as_posix(),
                         'crop_pixels':rect,'render_scale':5,'purpose':'read_source_glyphs_not_derive_missing_prices'})
        bm.close();p.close()
    document.close()
(OUT/'render-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print('manifest_entries',len(manifest))

"""Source-image row crops for side-by-side review; geometry never authorizes prices."""
import json,sys
from pathlib import Path
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
facts=json.loads((ROOT/'data/gold/framework-086/price-facts.json').read_text(encoding='utf8'))
inventory={r['id']:r for r in json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf8'))}
OUT=ROOT/'tmp/review03/quote-rows'
OUT.mkdir(parents=True,exist_ok=True)

def clusters(indices,gap=3):
    groups=[];bucket=[];last=-100
    for i in indices:
        if i-last>gap:
            if bucket:groups.append(round(float(np.mean(bucket))))
            bucket=[]
        bucket.append(i);last=i
    if bucket:groups.append(round(float(np.mean(bucket))))
    return groups

manifest=[];diagnostics=[]
for n in range(1,9):
    page_facts=[r for r in facts if r['page']==n]
    for sid,p in [('F3529',n),('F2047',n+13)]:
        path=ROOT/f'tmp/gold/ocr-images/{sid}-p{p:02}.png'
        im=Image.open(path).convert('RGB');a=np.asarray(im.convert('L'))
        cols=[x for x in clusters(np.where((a[600:900,:]<140).sum(axis=0)>120)[0]) if x>20]
        diag={'source_id':sid,'page':p,'columns':cols,'expected_rows':len(page_facts)}
        # Eleven borders are necessary to identify the table's physical columns.
        if len(cols)!=11:
            diag['status']='geometry_failed_columns; use_page_image';diagnostics.append(diag);continue
        strip_left=cols[3]+23;strip_right=strip_left+30
        lines=clusters(np.where((a[:,strip_left:strip_right]<140).sum(axis=1)>22)[0])
        # Header/body boundaries were visually inspected on the source pages.
        starts={'F3529':{1:568,2:332,3:330,4:332,5:332,6:334,7:334,8:326},
                'F2047':{1:617,2:394,3:392,4:392,5:394,6:392,7:397,8:385}}
        start=min(lines,key=lambda y:abs(y-starts[sid][n]))
        borders=[y for y in lines if y>=start]
        intervals=list(zip(borders,borders[1:]))
        # Non-price section headings and fee rows are visibly separate.
        if sid=='F3529':
            if n==1:intervals=[pair for pair in intervals if not (1300<pair[0]<1350)]
            if n==2:intervals=[pair for pair in intervals if not (2140<pair[0]<2190)]
            if n==8:intervals=intervals[:29]
        else:
            if n==1:intervals=[pair for pair in intervals if pair[0]!=1338]
            if n==2:intervals=[pair for pair in intervals if pair[0]!=2144]
            if n==8:intervals=intervals[:29]
        diag.update(borders=borders,status='row_count_agrees' if len(intervals)==len(page_facts) else 'geometry_failed_row_count',actual_rows=len(intervals))
        diagnostics.append(diag)
        if len(intervals)!=len(page_facts):continue
        for fact,(top,bottom) in zip(page_facts,intervals):
            rect=(cols[0]+3,max(0,top-3),cols[-1]-3,min(im.height,bottom+3))
            crop=im.crop(rect)
            scale=min(2,2450/crop.width)
            crop=crop.resize((round(crop.width*scale),round(crop.height*scale)),Image.Resampling.LANCZOS)
            target=OUT/f"{sid}-{fact['code']}.png";crop.save(target)
            manifest.append({'code':fact['code'],'source_id':sid,'sha256':inventory[sid]['sha256'],'page':p,
                'rect_original_pixels':rect,'column_borders_original_pixels':cols,'crop_scale':scale,
                'image':target.relative_to(ROOT).as_posix(),'geometry_status':'count_agrees; code_and_contents_not_yet_verified',
                'business_approved':False})
(ROOT/'tmp/review03/quote-row-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
(ROOT/'tmp/review03/quote-grid-diagnostics.json').write_text(json.dumps(diagnostics,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps([{'source':r['source_id'],'page':r['page'],'status':r['status'],'rows':r.get('actual_rows')} for r in diagnostics],indent=2))
print('row_images',len(manifest))

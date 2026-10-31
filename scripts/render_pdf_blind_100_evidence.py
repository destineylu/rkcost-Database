"""Render source-image evidence for the frozen blind-100 evaluation.

The images are cropped from ORIGINAL scanned page images or native PDFs,
not recomposed from OCR text. Does not modify any machine drafts.
"""
from pathlib import Path
import csv,json,io,math,sqlite3
import pymupdf
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01/qa-reports/blind-100-frozen-20261015/evaluation-results"
CROPS=QA/"source-image-evidence"
CROPS.mkdir(exist_ok=True)
fonts=[Path("C:/Windows/Fonts/msyh.ttc"),Path("C:/Windows/Fonts/simhei.ttf")]
def font(size):
    for p in fonts:
        if p.is_file():
            return ImageFont.truetype(str(p),size)
    return ImageFont.load_default()

def source_image(row,res=1.7):
    img=row.get("ocr_image") or ""
    if img and Path(img).is_file():
        return Image.open(img).convert("RGB"),1.0
    with pymupdf.open(Path(row["source_pdf"])) as pdf:
        pix=pdf[int(row["page"])-1].get_pixmap(matrix=pymupdf.Matrix(res,res),alpha=False)
        return Image.frombytes("RGB",(pix.width,pix.height),pix.samples),res

def area(im,rectangle,scaled,extra_up,extra_down):
    W,H=im.size
    if not rectangle:
        return im.crop((0,0,W,min(H,round(250*scaled))))
    x0,y0,x1,y1=[float(v)*scaled for v in rectangle]
    ytop=max(0,int(y0-extra_up));ybottom=min(H,int(y1+extra_down))
    return im.crop((0,ytop,W,max(ytop+1,ybottom)))

def fit(im,width,height):
    ratio=min(width/im.width,height/im.height)
    if ratio<1:
        im=im.resize((max(1,round(im.width*ratio)),max(1,round(im.height*ratio))),Image.Resampling.LANCZOS)
    return im

with (QA/"price-50-review.csv").open(encoding="utf-8-sig",newline="") as f:
    rows=list(csv.DictReader(f))
with (QA/"pages-100-review.csv").open(encoding="utf-8-sig",newline="") as f:
    pages=list(csv.DictReader(f))
print("INPUT",len(rows),len(pages),flush=True)
# Selected row with nearby printed row cells, preserving full table width.
for i,r in enumerate(rows,1):
    ev=json.loads(r["original_evidence_json"])
    im,scale=source_image(r)
    bbox=ev.get("row_bbox")
    if bbox and r.get("method","").startswith("NATIVE"):
        bbox=[v*scale for v in bbox]
        real_scale=1.0
    else:real_scale=1.0
    if bbox:
        up=max(55,int(im.height*.055))
        down=max(52,int(im.height*.045))
        part=area(im,bbox,real_scale,up,down)
    else:
        part=im
    part=fit(part,1460,390)
    sheet=Image.new("RGB",(1480,490),"white")
    d=ImageDraw.Draw(sheet)
    d.text((10,7),f"{i:02d} {r['source_id']} p{r['page']} {r['method'][:14]} {r['arithmetic_status']}",
           font=font(19),fill=(20,20,20))
    text=f"{(r['item_name'] or '')[:33]} | {r['unit']} | {r['quantity']} × {r['unit_price']} = {r['amount']}"
    d.text((10,36),text,font=font(20),fill=(15,15,15))
    sheet.paste(part,(max(0,(1480-part.width)//2),75))
    sheet.save(CROPS/f"{i:03d}.jpg",quality=80)
for start in range(1,51,3):
    idx=list(range(start,min(start+3,51)))
    out=Image.new("RGB",(1480,490*len(idx)),(242,242,242))
    for j,k in enumerate(idx):
        out.paste(Image.open(CROPS/f"{k:03d}.jpg"),(0,j*490))
    out.save(CROPS/f"sample-sheet-{start:03d}.jpg",quality=48,optimize=True)

# 100 page thumbnails for classification, with consistent visual orientation
for j,r in enumerate(pages,1):
    try:
        im,_=source_image(r,res=.65)
        fitted=fit(im,277,340)
        card=Image.new("RGB",(302,390),"white")
        d=ImageDraw.Draw(card)
        d.text((5,4),f"{j:03d} {r['source_id']} p{r['page']} {r['status'][:3]} row={r['draft_count']}",font=font(15),fill=(20,20,20))
        card.paste(fitted,((302-fitted.width)//2,34))
        card.save(CROPS/f"pg-{j:03d}.jpg",quality=72)
    except Exception as e:
        print("ERROR_PAGE_RENDER",j,r["source_id"],str(e)[:200])
for start in range(1,101,16):
    seq=list(range(start,min(start+16,101)))
    out=Image.new("RGB",(302*4,390*4),(230,230,230))
    for offset,k in enumerate(seq):
        p=CROPS/f"pg-{k:03d}.jpg"
        if p.exists():out.paste(Image.open(p),((offset%4)*302,(offset//4)*390))
    out.save(CROPS/f"page-sheet-{start:03d}.jpg",quality=48,optimize=True)
print("RENDERED",len(list(CROPS.glob("[0-9][0-9][0-9].jpg"))),"ROW_CROPS",len(list(CROPS.glob("sample-sheet-*.jpg"))),"ROW_SHEETS",len(list(CROPS.glob("page-sheet-*.jpg"))),"PAGE_SHEETS")

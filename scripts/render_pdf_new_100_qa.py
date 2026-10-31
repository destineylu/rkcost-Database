"""Create readable per-row original-PDF crops for a 50-row audit worklist.

No OCR labels are substituted for original-image evidence. Native PDFs are
rasterized directly. OCR scans use the stored original page image, not an
OCR text recreation. Outputs are reviewer evidence, not verified labels.
"""
from __future__ import annotations
import csv,json,sqlite3
from pathlib import Path
from PIL import Image,ImageFont,ImageDraw
import pymupdf
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01"
QA=BASE/"qa-reports/new-source-100-20261015"
DEST=QA/"original-page-row-crops"
FONT=Path("C:/Windows/Fonts/msyh.ttc")
FONT2=Path("C:/Windows/Fonts/simhei.ttf")


def font(size):
    for p in (FONT,FONT2):
        if p.is_file():return ImageFont.truetype(str(p),size=size)
    return ImageFont.load_default()


def get_image(row):
    if row["ocr_image"]:
        f=Path(row["ocr_image"])
        if f.is_file():
            return Image.open(f).convert("RGB"),1.
    src=Path(row["source_pdf"])
    with pymupdf.open(src) as pdf:
        pix=pdf[int(row["page"])-1].get_pixmap(matrix=pymupdf.Matrix(1.8,1.8),
                                               alpha=False)
        return Image.frombytes("RGB",(pix.width,pix.height),pix.samples),1.8


def crop_piece(im,rect,pad_y=30):
    w,h=im.size
    if rect:
        x0,y0,x1,y1=rect
        yc=(y0+y1)/2
        max_h=min(260,max(75,(y1-y0)+2*pad_y))
        top=max(0,int(yc-max_h/2))
        bottom=min(h,int(yc+max_h/2))
    else:
        top=0;bottom=min(h,220)
    return im.crop((0,top,w,bottom))


def make():
    with (QA/"price-row-50-to-review.csv").open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    DEST.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(f"file:{(BASE/'machine-drafts.sqlite3').as_posix()}?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    for i,row in enumerate(rows,1):
        evidence=json.loads(row["row_evidence"])
        im,scale=get_image(row)
        bbox=evidence.get("row_bbox")
        if bbox:
            bbox=[float(v)*scale for v in bbox]
        header_rect=None
        if row["ocr_json"]:
            data=json.loads(Path(row["ocr_json"]).read_text(encoding="utf8"))
            matched=c.execute("""select evidence_json from machine_row_drafts
                where source_id=? and page_number=? and item_name=? and
                      coalesce(quantity,'')=? and coalesce(unit_price,'')=?
                limit 1""",(row["source_id"],int(row["page"]),row["item_name"],
                            row["quantity"],row["unit_price"])).fetchone()
            if matched:
                hdr=json.loads(matched[0]).get("column_headers",[])
                ix=[j for x in hdr for j in x.get("ocr_box_indices",[]) if isinstance(j,int)]
                boxes=[data["rec_boxes"][j] for j in ix if j<len(data["rec_boxes"])]
                if boxes:
                    header_rect=[min(b[0] for b in boxes),min(b[1] for b in boxes),
                                 max(b[2] for b in boxes),max(b[3] for b in boxes)]
        if not header_rect:
            if row["route"]=="NATIVE":
                header_rect=[0,max(0,(bbox[1] if bbox else 170)-190),
                             im.width,max(0,(bbox[1] if bbox else 170)-130)]
            else:
                header_rect=[0,max(0,(bbox[1] if bbox else 160)-150),
                             im.width,max(0,(bbox[1] if bbox else 160)-100)]
        hdr_img=crop_piece(im,header_rect,pad_y=18)
        row_img=crop_piece(im,bbox,pad_y=45)
        card=Image.new("RGB",(1250,338),"white")
        d=ImageDraw.Draw(card)
        d.text((12,4),
               f"{row['sample_id']} {row['source_id']} p{row['page']}  {row['arithmetic_status']}",
               fill=(15,15,15),font=font(22))
        info=f"{row['item_name'][:35]}  |  {row['unit'] or '-'}  |  {row['quantity'] or '-'}  x  {row['unit_price'] or '-'}  =  {row['amount'] or '-'}"
        d.text((12,37),info,fill=(20,20,20),font=font(19))
        for pic,top,available in ((hdr_img,69,76),(row_img,155,175)):
            ratio=min(1250/pic.width,available/max(1,pic.height))
            pic=pic.resize((max(1,round(pic.width*ratio)),max(1,round(pic.height*ratio))))
            card.paste(pic,(0,top))
        d.line([(0,336),(1250,336)],fill=(120,120,120),width=2)
        card.save(DEST/(f"{i:03d}.jpg"),quality=82)
    for start in range(1,len(rows)+1,4):
        subset=[Image.open(DEST/(f"{i:03d}.jpg")).convert("RGB")
                for i in range(start,min(len(rows)+1,start+4))]
        sheet=Image.new("RGB",(1250,len(subset)*338),"white")
        for i,pic in enumerate(subset):sheet.paste(pic,(0,i*338))
        sheet.save(DEST/(f"sheet-{start:03d}.jpg"),quality=44,optimize=True)
    c.close()
    print("QA_ORIGINAL_IMAGE_CROPS",len(rows),"SHEETS",(len(rows)+3)//4,
          "OUT",DEST)


if __name__=="__main__":make()

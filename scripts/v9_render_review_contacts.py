"""Read-only source-page contact sheets to prioritize V9 original-image review.

Never modifies PDF, machine SQLite, frozen parsing or OCR artifacts.
"""
from __future__ import annotations
import sys
from pathlib import Path
from PIL import Image,ImageOps,ImageDraw,ImageFont
import pymupdf
from run_pdf_corpus_full import ROOT,DATA,sources,sha256

OUT=DATA/"v9-isolated-audit-20261018"/"source-contact-sheets"
SET={
"missing-three":[("F0919",1),("F2891",1),("F3014",1)],
"amount-frequency":[("F3321",3),("F3321",5),("F3321",8),("F3057",1)],
"amount-ocr-a":[("F1808",22),("F1808",34),("F1808",38),("F2007",10)],
"amount-ocr-b":[("F1538",16),("F1539",6),("F1568",1),("F1979",11)],
"amount-ocr-c":[("F3229",5),("F3229",8),("F3350",10),("F3541",1)],
}
def main():
    documents=sources()
    OUT.mkdir(exist_ok=True,parents=True)
    for key,items in SET.items():
        rendered=[]
        for sid,n in items:
            s=next(x for x in documents.values() if sid in x["aliases"])
            p=ROOT/s["rel"]
            if sha256(p)!=s["sha"]:raise RuntimeError("Source SHA mismatch "+sid)
            with pymupdf.open(p) as d:
                page=d[n-1]
                pix=page.get_pixmap(matrix=pymupdf.Matrix(1.1,1.1),alpha=False)
                im=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
            lim_width=800
            if im.width>lim_width:im.thumbnail((lim_width,1200))
            tile=Image.new("RGB",(lim_width+16,im.height+42),"white")
            tile.paste(im,((tile.width-im.width)//2,34))
            draw=ImageDraw.Draw(tile)
            draw.text((8,8),f"{sid} original PDF page {n} - SOURCE IMAGE",fill="black")
            rendered.append(tile)
        if not rendered:continue
        maxheight=max(im.height for im in rendered)
        cols=2 if len(rendered)>1 else 1
        rows=(len(rendered)+cols-1)//cols
        contact=Image.new("RGB",(cols*816,rows*maxheight+20),(238,238,238))
        for index,im in enumerate(rendered):
            contact.paste(im,((index%cols)*816,(index//cols)*maxheight))
        path=OUT/f"{key}.jpg"
        contact.save(path,quality=72,optimize=True)
        print(path,"pixels",contact.size,"bytes",path.stat().st_size)
if __name__=="__main__":main()

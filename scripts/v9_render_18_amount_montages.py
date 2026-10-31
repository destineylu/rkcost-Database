"""Readable 18-row suspect-amount contact sheets sourced from PDF row crops."""
from __future__ import annotations
from pathlib import Path
import json
from PIL import Image,ImageDraw
BASE=Path(__file__).resolve().parents[1]/"data/pdf-corpus-full-completion-01/v9-isolated-audit-20261018"
OUT=BASE/"41-amount-source-row-crops"/"visual-montages"
def main():
    latest=sorted(BASE.glob("v9-41-large-amount-source-review-*.json"))[-1]
    rows=[x for x in json.loads(latest.read_text("utf8")) if x["risk_class"]!="SOURCE_PRINTED_FREQUENCY_ARITHMETIC_MATCH"]
    OUT.mkdir(parents=True,exist_ok=True)
    for k in range(0,len(rows),3):
        group=rows[k:k+3]
        images=[]
        for r in group:
            with Image.open(r["source_crop"]["original_source_crop"]) as raw:
                im=raw.convert("RGB")
                if im.width>960:
                    im.resize((960,round(im.height*960/im.width)))
                    im.thumbnail((960,420))
                images.append(im.copy())
        w=990
        height=sum(x.height+54 for x in images)
        canvas=Image.new("RGB",(w,height),"white")
        draw=ImageDraw.Draw(canvas)
        cursor=0
        for r,im in zip(group,images):
            label=f"ANOMALY {r['index']:02d}   {r['source_id']} page {r['page']}   q={r['quantity']}  price={r['unit_price']}  recorded amount={r['machine_amount']}"
            draw.text((12,cursor+8),label,fill="black")
            canvas.paste(im,((w-im.width)//2,cursor+30))
            cursor+=im.height+54
        outfile=OUT/f"suspect-{k//3+1:02d}.jpg"
        canvas.save(outfile,quality=40,optimize=True)
        print(outfile.name,outfile.stat().st_size,canvas.size,[x["index"] for x in group])
if __name__=="__main__":main()

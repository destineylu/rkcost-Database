"""Create local visual evidence sheets for numeric OCR disagreements only."""
import csv,json
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,ImageOps,ImageEnhance
ROOT=Path(__file__).resolve().parents[1]
T=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/v16-row-candidate-triage"
C=T/"V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv"
B=T/"V16-2104-NUMERIC-CROP-INDEPENDENT-OCR.csv"
OUT=T/"V16-NUMERIC-CONFLICT-IMAGE-EVIDENCE"
OUT.mkdir(parents=True,exist_ok=True)
with C.open(encoding="utf-8-sig",newline="") as f:cands={r["candidate_id"]:r for r in csv.DictReader(f)}
with B.open(encoding="utf-8-sig",newline="") as f:base=list(csv.DictReader(f))
rows=[r for r in base if r["crop_statuses"]=="DONE;DONE;DONE" and
      (r["all_three_fields_agree"]!="True" or r["gpu_arithmetic_check"]!="GPU_CROP_TRIPLE_ARITHMETIC_PASS")]
fontpath=Path(r"C:\Windows\Fonts\arial.ttf")
try:font=ImageFont.truetype(str(fontpath),18)
except Exception:font=ImageFont.load_default()
def cell(im,box,w=420,h=90):
 x0,y0,x1,y1=map(float,box);pad=3
 crop=im.crop((max(0,int(x0)-pad),max(0,int(y0)-pad),min(im.width,int(x1)+pad+1),min(im.height,int(y1)+pad+1))).convert("L")
 crop=ImageOps.autocontrast(crop)
 scale=min((w-12)/max(1,crop.width),(h-12)/max(1,crop.height))
 crop=crop.resize((max(1,int(crop.width*scale)),max(1,int(crop.height*scale))),Image.Resampling.LANCZOS).convert("RGB")
 canvas=Image.new("RGB",(w,h),"white");canvas.paste(crop,((w-crop.width)//2,(h-crop.height)//2))
 return canvas
for batch in range(0,len(rows),3):
 group=rows[batch:batch+3]
 sheet=Image.new("RGB",(3*420,3*135),"white")
 draw=ImageDraw.Draw(sheet)
 for j,r in enumerate(group):
  c=cands[r["candidate_id"]]
  y=j*135
  label=(f'{r["source_id"]} p{r["page"]} y={r["row_y"]} | '
         f'original Q/P/A={r["original_quantity"]}/{r["original_unit_price"]}/{r["original_amount"]} | '
         f'GPU Q/P/A={r["gpu_quantity_text"]}/{r["gpu_unit_price_text"]}/{r["gpu_amount_text"]}')
  draw.rectangle((0,y,1259,y+24),fill=(235,235,235))
  draw.text((6,y+3),label[:150],fill="black",font=font)
  boxes=json.loads(c["numeric_box_json"])
  with Image.open(c["source_raster_path"]) as page:
   for k,role in enumerate(("quantity","unit_price","amount")):
    sheet.paste(cell(page,boxes[role]),(k*420,y+25))
  for x in (0,420,840,1259):draw.line((x,y+25,x,y+134),fill=(150,150,150),width=1)
  draw.line((0,y+134,1259,y+134),fill=(150,150,150),width=1)
 idx=batch//3+1
 png=OUT/f"V16-NUMERIC-CONFLICT-SHEET-{idx:02d}.png"
 jpg=OUT/f"V16-NUMERIC-CONFLICT-SHEET-{idx:02d}.jpg"
 sheet.save(png,optimize=True)
 sheet.save(jpg,quality=72,optimize=True,progressive=True)
 print("SHEET",idx,"ROWS",[(r["source_id"],r["page"]) for r in group],
       "PNG_BYTES",png.stat().st_size,"JPG_BYTES",jpg.stat().st_size,"PNG",str(png),"JPG",str(jpg))
print("TOTAL_CONFLICT_ROWS",len(rows))

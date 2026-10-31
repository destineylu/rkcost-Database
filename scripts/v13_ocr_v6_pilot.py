"""V13 pilot: genuinely independent PP-OCRv6_medium_rec on source JPEG crops.

No main database writes; v6 recognizes the original image pixels, not
machine text. The result is a second hypothesis, not source truth.
"""
from pathlib import Path
from PIL import Image
from paddlex import create_predictor
import json,csv,time
BASE=Path(__file__).resolve().parents[1]/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
CROPS=BASE/"v13-independent-v6-ocr"
CROPS.mkdir(exist_ok=True)
rows=list(csv.DictReader((BASE/"V12-294-HOLD-NAME-UNIT-CODE-OR-PROVENANCE.csv").open(encoding="utf-8-sig")))
items=[next(r for r in rows if r["source_id"]==sid and len(r["printed_item_code"])==11) for sid in ["F1457","F2808","F3170"]]
print("START_INIT",flush=True)
model=create_predictor(model_name="PP-OCRv6_medium_rec",model_dir=str(Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"),device="cpu")
print("MODEL_READY",flush=True)
for i,r in enumerate(items):
    bx=json.loads(r["printed_cells_ocr_box_json"])["printed_code"]
    im=Image.open(r["machine_ocr_image_path"]).convert("RGB")
    x0,y0,x1,y1=[int(float(z)) for z in bx]
    cr=im.crop((max(0,x0-4),max(0,y0-5),min(im.width,x1+5),min(im.height,y1+5)))
    cr=cr.resize((cr.width*3,cr.height*3))
    f=CROPS/f"pilot-{i}.png";cr.save(f)
    t=time.perf_counter()
    out=list(model.predict(input=str(f)))
    print("RESULT",r["source_id"],r["printed_item_code"],"elapsed",round(time.perf_counter()-t,2),
          str(out[0].json)[:450],flush=True)

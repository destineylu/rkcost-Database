"""Archive raw-source F3115 cell crops aligned to recorded OCR token bboxes.

No regenerated OCR, no user-price approval, no pixel overwrites.
Crops keep original source raster bytes/pixels; all indexes and sha256 saved.
"""
from __future__ import annotations
import json,hashlib,sqlite3
from pathlib import Path
from PIL import Image
from run_pdf_corpus_full import DATA,sha256
from pdf_ocr_table import reconstruct
ROOT=Path(__file__).resolve().parents[1]
V8=DATA/"blind100-repair-v8-20261016"
ROT=DATA/"blind100-repair-v3-20261016/qa-reports/rotated-ocr"
IMAGE=ROT/"F3115-p1-rotated-cw90.jpg"
OCR=ROT/"F3115-p1-rotated-cw90.json"
DIR=V8/"qa-reports/F3115-grid-cells"
LEDGER=DIR/"printed-cell-crop-evidence.json"

def run():
    if LEDGER.exists():raise RuntimeError("Cell source evidence already exists")
    original=json.loads(OCR.read_text("utf8"))
    rows,notes=reconstruct(original,image_path=IMAGE,image_sha256=sha256(IMAGE))
    assert not notes and len(rows)==15
    raw=original["rec_boxes"]
    DIR.mkdir(parents=True,exist_ok=True)
    out=[]
    with Image.open(IMAGE) as src:
        src=src.convert("RGB")
        for row in rows:
            e=row["evidence"];i=row["row_index"]
            tokens={z["ocr_box_index"]:z for z in e["row_tokens"]}
            def exactly_value(v,low,high):
                vals=[idx for idx,z in tokens.items() if z["text"]==v
                      and low<sum(z["bbox"][::2])/2<high]
                if len(vals)!=1:raise RuntimeError(f"F3115 printed token ambiguous {i}: {v} {vals}")
                return vals
            fields=dict(
                item_name=e["original_name_piece_indices"],
                facility_count=exactly_value(e["printed_facility_count"],480,560),
                single_visit_rate=exactly_value(e["printed_single_visit_rate"],1260,1355),
                annual_occurrences=exactly_value(e["printed_annual_visits"],1350,1440),
                annual_amount=exactly_value(e["printed_annual_total"],1430,1520))
            rec=dict(row_index=i,building=e["source_building_group"],
                source_name=row["item_name"],printed_facility_count=e["printed_facility_count"],
                printed_single_visit_rate=e["printed_single_visit_rate"],
                printed_annual_occurrences=e["printed_annual_visits"],
                printed_annual_amount=e["printed_annual_total"],cropped_cells={})
            for field,indices in fields.items():
                allboxes=[raw[j] for j in indices]
                x0=max(0,int(min(b[0] for b in allboxes))-9)
                y0=max(0,int(min(b[1] for b in allboxes))-7)
                x1=min(src.width,int(max(b[2] for b in allboxes))+9)
                y1=min(src.height,int(max(b[3] for b in allboxes))+7)
                name=f"F3115-row{i:02d}-{field}.png"
                crop=DIR/name
                src.crop((x0,y0,x1,y1)).save(crop)
                rec["cropped_cells"][field]=dict(source_ocr_token_indices=indices,
                    source_pixel_rectangle=[x0,y0,x1,y1],
                    filename=name,sha256=sha256(crop))
            out.append(rec)
    assert len(out)==15 and sum(len(z["cropped_cells"]) for z in out)==75
    data=dict(source_id="F3115",page=1,source_image=str(IMAGE),
         source_image_sha256=sha256(IMAGE),source_OCR=str(OCR),
         source_OCR_sha256=sha256(OCR),ocr_rotation_clockwise=90,
         evidence_kind="ORIGINAL_PRINTED_SOURCE_PIXEL_CELL_CROPS_MATCHED_TO_FROZEN_OCR",
         local_independent_cell_OCR_newly_run=False,
         source_OCR_files_unmodified=True,
         human_price_approval=False,rows=out)
    LEDGER.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print("ROW_CROPS",len(out),"SAVED_CELL_IMAGES",sum(len(z["cropped_cells"]) for z in out),
          "LEDGER",LEDGER,"SHA",sha256(LEDGER))
if __name__=="__main__":run()

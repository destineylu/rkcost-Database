"""Isolated pilot of independently detected page text regions with PP-OCRv6
medium_det, to test whether it can find rows that v5 detection missed.

No model API/network, no edits to frozen OCR or pricing database.
"""
from pathlib import Path
from paddlex import create_predictor
from PIL import Image
import json,time,sqlite3
ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/machine-drafts.sqlite3"
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
OUT=QA/"v14-independent-v6-page-detection-pilot"
OUT.mkdir(exist_ok=True)
model_dir=Path.home()/".paddlex/official_models/PP-OCRv6_medium_det"
print("DET_MODEL_INIT",flush=True)
model=create_predictor(model_name="PP-OCRv6_medium_det",model_dir=str(model_dir),device="cpu")
print("DET_MODEL_READY",flush=True)
for sid,page in [("F0077",4),("F1232",23)]:
    with sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True) as db:
        record=db.execute("select image_path,ocr_json,draft_count from machine_page_checkpoint where source_id=? and page_number=?",(sid,page)).fetchone()
    if not record or record[2]!=0:raise ValueError("Original page changed")
    t=time.perf_counter()
    result=list(model.predict(input=str(Path(record[0]))))
    if len(result)!=1:raise ValueError("Detector returned invalid page")
    raw=result[0].json
    payload=raw.get("res",raw)
    fields={k:(len(v) if isinstance(v,(list,tuple)) else str(v)[:130]) for k,v in payload.items()}
    data=dict(source_id=sid,page=page,independent_detection_model="PP-OCRv6_medium_det",
       detected_result_field_shapes=fields,wall_time_seconds=round(time.perf_counter()-t,2),
       original_main_ocr_drafts_zero=True,
       original_OCR_fields_not_auto_modified=True,
       page_original_PDF_price_row_count_not_complete=True)
    path=OUT/f"{sid}-p{page}-v6-det-metadata.json"
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
    print("INDEPENDENT_DETECTION_PILOT",json.dumps(data,ensure_ascii=False),flush=True)

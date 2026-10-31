"""GPU OCR parity on known price-bearing rotated pages and reconstructed rows.

Read-only source DB; writes under gpu-trial-evidence/rotation-parity only.
"""
from __future__ import annotations
import json
import sqlite3
import difflib
import time
from pathlib import Path
import numpy as np
from PIL import Image

from benchmark_pdf_ocr_gpu import setup_isolated_cuda_dll_paths
from run_pdf_corpus_full import DATA
from pdf_ocr_table import reconstruct

BASE=DATA/"machine-all-14265-bulk-20261017"
OUT=DATA/"gpu-trial-evidence"/"rotation-parity"
SAMPLES=[("F2009",27),("F1747",11),("F1811",13),
         ("F1787",10),("F1726",9),("F1692",9),("F1335",1)]

def norm(row):
    return tuple(str(row.get(k) or "") for k in
                 ("item_name","project_feature","unit","quantity","unit_price","amount"))

def main():
    setup_isolated_cuda_dll_paths()
    from paddleocr import PaddleOCR
    modelroot=Path.home()/".paddlex"/"official_models"
    start=time.monotonic()
    engine=PaddleOCR(
        text_detection_model_name="PP-OCRv5_server_det",
        text_recognition_model_name="PP-OCRv5_server_rec",
        text_detection_model_dir=str(modelroot/"PP-OCRv5_server_det"),
        text_recognition_model_dir=str(modelroot/"PP-OCRv5_server_rec"),
        use_doc_orientation_classify=False,use_doc_unwarping=False,
        use_textline_orientation=False,device="gpu:0",cpu_threads=2)
    init=time.monotonic()-start
    OUT.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(f"file:{(BASE/'machine-drafts.sqlite3').resolve().as_posix()}?mode=ro",
                         uri=True,timeout=30) as conn:
        checkpoints={}
        for sid,page in SAMPLES:
            r=conn.execute(
                "select method,image_path,ocr_json,image_sha256,draft_count "
                "from machine_page_checkpoint where source_id=? and page_number=?",(sid,page)).fetchone()
            if not r or not r[0].startswith("OCR:FRESH_ROTATED") or not Path(r[1]).is_file() or not Path(r[2]).is_file():
                raise RuntimeError(f"Missing rotated source evidence {sid} p{page}")
            checkpoints[(sid,page)]=r
    records=[]
    for sid,page in SAMPLES:
        method,image_path,ocr_path,image_sha,draft_count=checkpoints[(sid,page)]
        arr=np.asarray(Image.open(image_path).convert("RGB"))[:,:,::-1].copy()
        start=time.monotonic()
        result=list(engine.predict(arr))
        elapsed=time.monotonic()-start
        dst=OUT/f"{sid}-p{page:03d}-gpu.json"
        result[0].save_to_json(str(dst))
        new=json.loads(dst.read_text(encoding="utf8"))
        old=json.loads(Path(ocr_path).read_text(encoding="utf8"))
        oldrows,oldreview=reconstruct(old,image_path=Path(image_path),image_sha256=image_sha)
        newrows,newreview=reconstruct(new,image_path=Path(image_path),image_sha256=image_sha)
        a=[norm(r) for r in oldrows];b=[norm(r) for r in newrows]
        oldtext=old.get("rec_texts",[]);newtext=new.get("rec_texts",[])
        rec=dict(source_id=sid,page=page,cpu_saved_draft_count=draft_count,
                 cpu_reconstructed_rows=len(a),gpu_reconstructed_rows=len(b),
                 reconstructed_rows_exact_equal=a==b,
                 original_vs_gpu_ocr_exact_equal=oldtext==newtext,
                 original_vs_gpu_ocr_similarity=round(difflib.SequenceMatcher(
                        None,"|".join(oldtext),"|".join(newtext)).ratio(),5),
                 gpu_inference_sec=round(elapsed,3),gpu_ocr_json=str(dst),
                 cpu_ocr_json=str(ocr_path),risk="UNVERIFIED_PRICE_GROUND_TRUTH")
        print("RESULT",json.dumps(rec,ensure_ascii=False),flush=True)
        records.append(rec)
    summary=dict(n=len(records),init_sec=round(init,3),
            total_gpu_inference_sec=round(sum(x["gpu_inference_sec"] for x in records),3),
            price_row_binding_equal_count=sum(r["reconstructed_rows_exact_equal"] for r in records),
            ocr_text_exact_count=sum(r["original_vs_gpu_ocr_exact_equal"] for r in records),
            n_price_rows_cpu=sum(r["cpu_reconstructed_rows"] for r in records),
            n_price_rows_gpu=sum(r["gpu_reconstructed_rows"] for r in records),
            isolated_from_production=True,ready_for_production=False,
            records=records)
    (OUT/"rotation-parity-summary.json").write_text(
        json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print("SUMMARY",json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__=="__main__":
    main()

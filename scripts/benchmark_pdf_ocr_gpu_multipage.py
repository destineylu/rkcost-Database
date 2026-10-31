"""Multi-source GPU-vs-CPU OCR parity check, entirely outside production.

Tests saved 8 scanned pages from price, rotation-heavy and ordinary sources;
same cached JPEG, same OCRv5 server models, never edits machine SQLite.
"""
from __future__ import annotations
import difflib
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

from benchmark_pdf_ocr_gpu import setup_isolated_cuda_dll_paths
from run_pdf_corpus_full import DATA, ROOT, sources

BASE=DATA/"machine-all-14265-bulk-20261017"
OUT=DATA/"gpu-trial-evidence"/"multipage"
SAMPLES=[
    ("F0077",4),("F2009",27),("F1747",11),("F1811",13),
    ("F1609",20),("F1607",10),("F1992",6),("F1604",20),
]
NUMBER=re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")

def main():
    setup_isolated_cuda_dll_paths()
    from paddleocr import PaddleOCR
    import paddle
    if not paddle.is_compiled_with_cuda():
        raise RuntimeError("GPU trial must use CUDA Paddle")
    folder=Path.home()/".paddlex"/"official_models"
    started=time.monotonic()
    engine=PaddleOCR(text_detection_model_name="PP-OCRv5_server_det",
      text_recognition_model_name="PP-OCRv5_server_rec",
      text_detection_model_dir=str(folder/"PP-OCRv5_server_det"),
      text_recognition_model_dir=str(folder/"PP-OCRv5_server_rec"),
      use_doc_orientation_classify=False,use_doc_unwarping=False,
      use_textline_orientation=False,device="gpu:0",cpu_threads=2)
    init=time.monotonic()-started
    indexed=sources()
    OUT.mkdir(parents=True,exist_ok=True)
    details=[]
    for sid,page in SAMPLES:
        source=next((s for s in indexed.values() if sid in s["aliases"]),None)
        if not source:
            print("MISSING_SOURCE",sid,flush=True);continue
        stem=f"{source['sha'][:20]}-p{page:05d}"
        image=BASE/"rendered"/f"{stem}.jpg"
        old=BASE/"ocr-json"/f"{stem}.json"
        if not image.is_file() or not old.is_file():
            print("MISSING_SOURCE_EVIDENCE",sid,page,flush=True);continue
        arr=np.asarray(Image.open(image).convert("RGB"))[:,:,::-1].copy()
        start=time.monotonic()
        result=list(engine.predict(arr))
        elapsed=time.monotonic()-start
        if len(result)!=1:
            raise RuntimeError(f"predict count {sid} {page}")
        save=OUT/f"{sid}-page{page:03d}-gpu.json"
        result[0].save_to_json(str(save))
        gpu=json.loads(save.read_text(encoding="utf8"))
        cpu=json.loads(old.read_text(encoding="utf8"))
        gt=gpu.get("rec_texts") or []
        ct=cpu.get("rec_texts") or []
        cpu_blob="|".join(ct)
        gpu_blob="|".join(gt)
        equal=ct==gt
        similarity=difflib.SequenceMatcher(None,cpu_blob,gpu_blob).ratio()
        gpu_num=set(NUMBER.findall(gpu_blob))
        cpu_num=set(NUMBER.findall(cpu_blob))
        overlap=(len(gpu_num&cpu_num)/len(cpu_num) if cpu_num else 1)
        row=dict(source_id=sid,page_number=page,
          gpu_inference_seconds=round(elapsed,3),
          gpu_lines=len(gt),cpu_lines=len(ct),
          exactly_same_ocr_text=equal,
          text_similarity=round(similarity,5),
          cpu_distinct_numbers=len(cpu_num),
          gpu_distinct_numbers=len(gpu_num),
          numerical_token_overlap=round(overlap,5),
          source_image=str(image),
          production_ocr_json=str(old),
          gpu_evidence_json=str(save))
        details.append(row)
        print("SAMPLE",json.dumps(row,ensure_ascii=False),flush=True)
    summary=dict(samples=len(details),gpu_model_init_seconds=round(init,3),
         GPU_MODEL="PP-OCRv5_server_det + PP-OCRv5_server_rec",
         gpu_device=paddle.get_device(),
         exact_text_parity=sum(r["exactly_same_ocr_text"] for r in details),
         minimum_similarity=min((r["text_similarity"] for r in details),default=0),
         minimum_numeric_overlap=min((r["numerical_token_overlap"] for r in details),default=0),
         total_gpu_inference_seconds=round(sum(r["gpu_inference_seconds"] for r in details),3),
         isolated_no_production_changes=True,
         approval_required_before_production=True,
         samples_detail=details)
    (OUT/"parity-summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print("SUMMARY",json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
    if len(details)<5:
        raise RuntimeError("Insufficient 5-page comparative evidence")
if __name__=="__main__":
    main()

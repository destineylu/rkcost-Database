"""Isolated GPU OCR validation against existing saved F0077 price-page evidence.

Usage: <GPU trial venv python> scripts/benchmark_pdf_ocr_gpu.py
Writes ONLY to gpu-trial-evidence/. Never touches machine SQLite/frozen OCR.
"""
from __future__ import annotations
import hashlib
import json
import os
import sys
import time
import site
from pathlib import Path

import numpy as np
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data/pdf-corpus-full-completion-01"
BASE=DATA/"machine-all-14265-bulk-20261017"
OUT=DATA/"gpu-trial-evidence"
SOURCE_ID="F0077"
PAGE_NO=4

_dll_handles=[]


def setup_isolated_cuda_dll_paths():
    """Resolve CUDA pip wheels in this venv; never modify system PATH."""
    roots=[Path(sys.prefix)/"Lib"/"site-packages"/"nvidia"]
    for root in roots:
        if not root.is_dir():
            continue
        for folder in root.iterdir():
            for suffix in ("bin","lib"):
                path=folder/suffix
                if path.is_dir():
                    os.environ["PATH"]=str(path)+os.pathsep+os.environ.get("PATH","")
                    if hasattr(os,"add_dll_directory"):
                        _dll_handles.append(os.add_dll_directory(str(path)))
                    print("CUDA_DLL_PATH",path,flush=True)


def main():
    setup_isolated_cuda_dll_paths()
    import paddle
    print("python",sys.executable,"paddle",paddle.__version__,
          "cuda_build",paddle.is_compiled_with_cuda(),
          "device",paddle.get_device(),flush=True)
    if not paddle.is_compiled_with_cuda():
        raise RuntimeError("The trial environment does not have a CUDA-enabled Paddle")
    from run_pdf_corpus_full import sources
    from paddleocr import PaddleOCR
    src=next(x for x in sources().values() if SOURCE_ID in x["aliases"])
    stem=f"{src['sha'][:20]}-p{PAGE_NO:05d}"
    img=BASE/"rendered"/(stem+".jpg")
    old=BASE/"ocr-json"/(stem+".json")
    if not (img.is_file() and old.is_file()):
        raise FileNotFoundError(f"Missing existing production evidence: {img}")
    folder=Path.home()/".paddlex"/"official_models"
    det=folder/"PP-OCRv5_server_det"
    rec=folder/"PP-OCRv5_server_rec"
    start=time.monotonic()
    engine=PaddleOCR(
        text_detection_model_name="PP-OCRv5_server_det",
        text_recognition_model_name="PP-OCRv5_server_rec",
        text_detection_model_dir=str(det),
        text_recognition_model_dir=str(rec),
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        device="gpu:0",cpu_threads=2)
    init_sec=time.monotonic()-start
    pixels=np.asarray(Image.open(img).convert("RGB"))[:,:,::-1].copy()
    start=time.monotonic()
    prediction=list(engine.predict(pixels))
    sec=time.monotonic()-start
    if len(prediction)!=1:raise RuntimeError("GPU prediction count mismatch")
    OUT.mkdir(exist_ok=True,parents=True)
    result=OUT/"F0077-p4-gpu-ocr.json"
    prediction[0].save_to_json(str(result))
    gpu=json.loads(result.read_text(encoding="utf8"))
    cpu=json.loads(old.read_text(encoding="utf8"))
    gpu_texts=gpu.get("rec_texts") or []
    cpu_texts=cpu.get("rec_texts") or []
    keyphrases=("unit price","qty","amount","864.00","4,625.00")
    gpu_blob=" ".join(str(x) for x in gpu_texts).lower()
    cpu_blob=" ".join(str(x) for x in cpu_texts).lower()
    metrics=dict(
        gpu_inference_seconds=round(sec,3),
        model_init_seconds=round(init_sec,3),
        source_id=SOURCE_ID,page=PAGE_NO,
        gpu_text_count=len(gpu_texts),cpu_text_count=len(cpu_texts),
        compare_keywords={k:dict(cpu=k in cpu_blob,gpu=k in gpu_blob)
                          for k in keyphrases},
        gpu_result_path=str(result),
        source_ocr_json=str(old),
        source_image=str(img),
        benchmark_does_not_change_machine_db=True,
        not_yet_approved_for_production=True)
    dest=OUT/"F0077-p4-gpu-benchmark-summary.json"
    dest.write_text(json.dumps(metrics,ensure_ascii=False,indent=2),
                    encoding="utf8")
    print(json.dumps(metrics,ensure_ascii=False,indent=2),flush=True)
if __name__=="__main__":
    main()

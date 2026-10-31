"""V16 RTX 5070 Ti GPU smoke + source-crop recognition parity/latency test.

No writes to machine source, V9 queue or official Registry. Requires installed
GPU PaddlePaddle in isolated runtime/v16-gpu-venv and CPU-evaluated V14
reference OCR of original numeric source-image crops. GPU-only inference
must fail closed if Paddle sees no CUDA device.
"""
from __future__ import annotations
import argparse,hashlib,json,sys,time
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
import numpy as np
from paddlex import create_predictor
import paddle
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
JOURNAL=QA/"v14-zero-draft-1501-geometry/v14-1063-v6-cell-independent-readback.jsonl"
OUTPUT=ROOT/"runtime/v16-gpu-benchmark.json"
MODEL=Path.home()/".paddlex/official_models/PP-OCRv6_medium_rec"
def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as fp:
        for chunk in iter(lambda:fp.read(1<<20),b""):h.update(chunk)
    return h.hexdigest()
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--device",choices=["gpu:0","cpu"],default="gpu:0")
    ap.add_argument("--max-crops",type=int,default=48)
    p=ap.parse_args()
    gpu=p.device=="gpu:0"
    if gpu:
        assert paddle.is_compiled_with_cuda(), "GPU PaddlePaddle is not installed/loaded"
        assert paddle.device.cuda.device_count()>0, "PaddlePaddle sees no NVIDIA GPU"
        paddle.set_device("gpu:0")
        tensor=paddle.to_tensor([[0.1,0.5],[0.7,1.2]])
        res=(tensor@tensor).numpy()
        assert np.isfinite(res).all()
    print("CUDA_SMOKE",dict(Paddle=paddle.__version__,
       gpu_build=paddle.is_compiled_with_cuda(),
       device_count=paddle.device.cuda.device_count() if paddle.is_compiled_with_cuda() else 0,
       requested=p.device),flush=True)
    refs=[]
    for line in JOURNAL.open("r",encoding="utf8"):
        r=json.loads(line)
        if r["all_three_independent_numeric_cells_consistent"]:
            for role,cell in r["independent_OCRv6_cell_evidence"].items():
                if cell["score"]>=.92 and cell["text"]:
                    refs.append((r["v14_row_evidence_key"],role,cell["image_crop"],
                                 cell["text"],cell["score"]))
        if len(refs)>=p.max_crops*2:break
    refs=refs[:p.max_crops]
    assert len(refs)>=24
    print("SAMPLES",len(refs),"MODEL",MODEL,flush=True)
    t0=time.perf_counter()
    model=create_predictor(model_name="PP-OCRv6_medium_rec",model_dir=str(MODEL),
                           device=p.device)
    init=time.perf_counter()-t0
    print("MODEL_READY",round(init,2),"seconds",flush=True)
    mismatches=[]; timings=[]
    for i,(key,role,path,expected,score) in enumerate(refs,1):
        assert Path(path).is_file(), "Frozen source crop has been removed"
        t=time.perf_counter()
        predictions=list(model.predict(input=str(Path(path))))
        latency=time.perf_counter()-t
        assert len(predictions)==1
        data=predictions[0].json
        obj=data.get("res",data)
        actual=str(obj.get("rec_text","")).strip()
        if actual!=expected:
            mismatches.append(dict(row_key=key,role=role,cpu_reference=expected,gpu_readback=actual,
                                   saved_cpu_conf=score,
                                   observed_conf=float(obj.get("rec_score") or 0)))
        timings.append(latency)
        if i%12==0:print("GPU_OCR_BENCH",i,"/",len(refs),
                    "MEAN_INFER_S",round(sum(timings)/len(timings),3),
                    "EXACT_PARITY_SO_FAR",i-len(mismatches),flush=True)
    exact=(len(refs)-len(mismatches))/len(refs)
    valid=exact>=.98
    report=dict(recorded=datetime.now(timezone.utc).isoformat(),
        device=p.device, paddle=paddle.__version__, paddle_has_gpu=paddle.is_compiled_with_cuda(),
        GPU_device_count=paddle.device.cuda.device_count() if paddle.is_compiled_with_cuda() else 0,
        reference_V14_second_cpu_OCR_model="PP-OCRv6_medium_rec",
        gpu_OCR_model="PP-OCRv6_medium_rec",
        original_image_crop_count=len(refs),
        gpu_predictor_load_seconds=round(init,3),
        average_inference_seconds_per_source_crop=round(sum(timings)/len(timings),4),
        exact_text_parity_fraction=round(exact,6),
        parity_min_threshold=.98,
        parity_acceptance=valid,
        discrepancies=mismatches,
        original_OCR_database_and_Registry_unmodified=True)
    OUTPUT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print("GPU_BENCH_RESULT",json.dumps({k:v for k,v in report.items() if k!="discrepancies"},
                                     ensure_ascii=False),flush=True)
    if not valid:raise RuntimeError("GPU/CPU same image text OCR diverges - no production switch")
if __name__=="__main__":main()

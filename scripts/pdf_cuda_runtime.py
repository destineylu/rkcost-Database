"""Private CUDA wheel runtime loader for a dedicated PaddleGPU virtualenv.

Only changes the current process' DLL paths, not the machine/system PATH.
"""
from __future__ import annotations
import os
import sys
from pathlib import Path
_handles=[]

def prepare():
    root=Path(sys.prefix)/"Lib"/"site-packages"/"nvidia"
    if not root.is_dir():
        raise RuntimeError(f"GPU virtualenv CUDA libs missing: {root}")
    for package in ("cublas","cuda_runtime","cudnn","cufft","curand","cusolver","cusparse"):
        for subfolder in ("bin","lib"):
            path=root/package/subfolder
            if path.is_dir():
                os.environ["PATH"]=str(path)+os.pathsep+os.environ.get("PATH","")
                if hasattr(os,"add_dll_directory"):
                    _handles.append(os.add_dll_directory(str(path)))
    cudnn=root/"cudnn"/"bin"/"cudnn64_9.dll"
    if not cudnn.is_file():
        raise RuntimeError("CUDA installation missing cudnn64_9.dll")
    import paddle
    if not paddle.is_compiled_with_cuda() or not paddle.device.cuda.device_count():
        raise RuntimeError("CUDA Paddle not available, refuse silent CPU fallback")
    return paddle.get_device()

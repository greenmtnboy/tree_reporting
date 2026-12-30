"""Single-threaded benchmark bridge for a fixed batch of eight model windows."""

import ctypes as ct
from pathlib import Path

import numpy as np
import onnxruntime as ort


class Swin:
    def __init__(self, path, reference):
        if ort.__version__ != "1.24.4":
            raise RuntimeError("This native experiment requires onnxruntime-directml 1.24.4")
        if not reference or any(x.dtype != np.float32 for x in reference.values()):
            raise ValueError("Expected FP32 reference maps")
        self.outputs = {key: np.empty_like(v) for key, v in reference.items()}
        folder = Path(ort.__file__).parent / "capi"
        self.dml = ct.WinDLL(str(folder / "DirectML.dll"))
        self.runtime = ct.WinDLL(str(folder / "onnxruntime.dll"))
        self.runtime.OrtGetApiBase.restype = ct.c_void_p
        self.lib = ct.CDLL(str(path.resolve() / "swin.dll"))
        self.lib.start.argtypes = [ct.c_void_p, ct.c_wchar_p]
        self.lib.start.restype = ct.c_char_p
        self.lib.predict.argtypes = [
            ct.c_void_p,
            ct.POINTER(ct.c_void_p),
            ct.POINTER(ct.c_size_t),
            ct.c_size_t,
        ]
        self.lib.predict.restype = ct.c_char_p
        self.lib.stop.restype = None
        error = self.lib.start(self.runtime.OrtGetApiBase(), str(path.resolve()))
        if error:
            raise RuntimeError(error.decode(errors="replace"))

    def run(self, x):
        if x.shape != (8, 4, 512, 512) or x.dtype != np.float32 or not x.flags.c_contiguous:
            raise ValueError("Expected contiguous 8x4x512x512 float32")
        n = len(self.outputs)
        outs = (ct.c_void_p * n)(*(v.ctypes.data for v in self.outputs.values()))
        sizes = (ct.c_size_t * n)(*(v.size for v in self.outputs.values()))
        error = self.lib.predict(x.ctypes.data, outs, sizes, n)
        if error:
            raise RuntimeError(error.decode(errors="replace"))
        return self.outputs

    def close(self):
        self.lib.stop()

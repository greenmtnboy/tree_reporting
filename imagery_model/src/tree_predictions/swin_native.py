"""Opt-in FP32 window attention for the ranked sparse DirectML backend."""

from __future__ import annotations

import ctypes as ct
import sys
import tempfile
from pathlib import Path

import numpy as np

from tree_predictions.sparse_classification import CAPACITY, PACK_SIDE

# Default for the original start_swin_v1 ABI. The bulk decoder feeds up to
# eight windows per call. Splitting here bounds the sessions' GPU arenas.
BATCH = 4
REGION = (30, 196)


def output_shapes(outputs, batch=BATCH):
    """Match native output order and allow additional scalar maps on the center grid."""
    from onnx import TensorProto

    from tree_predictions.point_predict import TOP_SPECIES

    core = (REGION[1], REGION[1])
    packed = (PACK_SIDE, PACK_SIDE)
    required = {
        "candidate_floor": (),
        "candidate_index": (CAPACITY,),
        "center_logits": core,
        "crown_log1p": packed,
        "dbh_log1p": packed,
        "genus_confidence": packed,
        "genus_id": packed,
        "species_confidence": (TOP_SPECIES, *packed),
        "species_id": (TOP_SPECIES, *packed),
    }
    shapes = {}
    for output in outputs:
        name = output.name
        tensor = output.type.tensor_type
        shape = required.get(name, core)
        # Slice dimensions are symbolic in the export. The native runner
        # checks the actual element count before copying each output.
        dims = tensor.shape.dim
        if (
            name in shapes
            or tensor.elem_type != TensorProto.FLOAT
            or len(dims) != len(shape) + 1
            or any(
                d.HasField("dim_value") and d.dim_value != size
                for d, size in zip(dims, (batch, *shape), strict=True)
            )
        ):
            raise ValueError(f"Unexpected ranked Swin output layout for {name}")
        shapes[name] = shape
    missing = required.keys() - shapes.keys()
    if missing:
        raise ValueError(f"Missing ranked Swin outputs {sorted(missing)}")
    return shapes


class Swin:
    """Called only while holding OnnxNetwork.lock, including during shutdown."""

    region = REGION
    _predict_pair = None

    def __init__(
        self,
        directory,
        graph,
        adapter,
        *,
        mlp=False,
        grid_attention=False,
        blocks=False,
        batch=BATCH,
    ):
        import onnxruntime as ort

        from tree_predictions.swin_partition import split

        if ort.__version__ != "1.24.4":
            raise ValueError("Swin attention requires onnxruntime-directml 1.24.4")
        if batch != BATCH and (not blocks or batch not in (1, 2)):
            raise ValueError("Smaller Swin batches require native blocks and one or two windows")
        self.batch = batch
        directory = Path(directory).resolve()
        folder = Path(ort.__file__).parent / "capi"
        self.dml = ct.WinDLL(str(folder / "DirectML.dll"))
        self.runtime = ct.WinDLL(str(folder / "onnxruntime.dll"))
        self.runtime.OrtGetApiBase.restype = ct.c_void_p
        self.lib = ct.CDLL(str(directory / "swin.dll"))
        extra = ()
        types = [ct.c_void_p, ct.c_wchar_p, ct.c_wchar_p, ct.c_int]
        init = self.lib.start_swin_v1
        if batch != BATCH:
            init = getattr(self.lib, "start_swin_v2", None)
            if init is None:
                raise ValueError("Rebuild native/swin/build.ps1 for --swin-batch-size")
            types.append(ct.c_int)
            extra = (batch,)
        init.argtypes = types
        init.restype = ct.c_char_p
        self.lib.predict.argtypes = [
            ct.c_void_p,
            ct.POINTER(ct.c_void_p),
            ct.POINTER(ct.c_size_t),
            ct.c_size_t,
        ]
        self.lib.predict.restype = ct.c_char_p
        self._predict_pair = getattr(self.lib, "predict_pair", None) if blocks else None
        if self._predict_pair is not None:
            self._predict_pair.argtypes = self.lib.predict.argtypes
            self._predict_pair.restype = ct.c_char_p
        self.lib.stop.restype = None
        self.closed = True
        # Private partitions avoid stale weights, inter-process races and
        # persisting a second copy of the model. ORT loads these at startup.
        with tempfile.TemporaryDirectory(dir=graph.parent, ignore_cleanup_errors=True) as parts:
            shapes = output_shapes(
                split(
                    graph, Path(parts), batch, mlp=mlp, grid_attention=grid_attention, blocks=blocks
                ),
                batch,
            )
            self.outputs = {
                key: np.empty((batch, *shape), np.float32) for key, shape in shapes.items()
            }
            error = init(self.runtime.OrtGetApiBase(), str(directory), parts, adapter, *extra)
            if error:
                raise RuntimeError(error.decode(errors="replace"))
            self.closed = False

    def _dispatch(self, x, pair=None):
        outputs = self.outputs if pair is None else pair
        predict = self.lib.predict if pair is None else self._predict_pair
        n = len(outputs)
        outs = (ct.c_void_p * n)(*(v.ctypes.data for v in outputs.values()))
        sizes = (ct.c_size_t * n)(*(v.size for v in self.outputs.values()))
        error = predict(x.ctypes.data, outs, sizes, n)
        if error:
            raise RuntimeError(error.decode(errors="replace"))

    def run(self, x):
        if self.closed or x.dtype != np.float32 or x.shape[1:] != (4, 512, 512) or not len(x):
            raise ValueError("Expected an active runner and FP32 512px windows")
        # Workers release the lock before decoding. Never return a view of
        # shared scratch, even for a single full dispatch.
        result = {k: np.empty((len(x), *v.shape[1:]), np.float32) for k, v in self.outputs.items()}
        pair = 2 * self.batch
        if self._predict_pair is not None and len(x) % pair == 0:
            # Each pair writes into its own rows. If any pair fails, the
            # caller discards the entire result and retries every window.
            for start in range(0, len(x), pair):
                rows = slice(start, start + pair)
                outputs = result if len(x) == pair else {k: v[rows] for k, v in result.items()}
                self._dispatch(np.ascontiguousarray(x[rows]), pair=outputs)
            return result
        for start in range(0, len(x), self.batch):
            windows = np.ascontiguousarray(x[start : start + self.batch])
            count = len(windows)
            if count < self.batch:
                # Swin never attends across images. Pad only the final dispatch.
                padded = np.zeros((self.batch, *x.shape[1:]), np.float32)
                padded[:count] = windows
                windows = padded
            self._dispatch(windows)
            for key, values in self.outputs.items():
                result[key][start : start + count] = values[:count]
        if not all(np.isfinite(value).all() for value in result.values()):
            raise RuntimeError("Non-finite shader output")
        return result

    def min_headroom_bytes(self):
        """Minimum local budget remaining at dispatch, if the DLL reports it."""
        read = getattr(self.lib, "swin_min_headroom", None)
        if not self.closed and read is not None:
            read.restype = ct.c_uint64
            value = read()
            if value != (1 << 64) - 1:
                return value
        return None

    def close(self):
        if not self.closed:
            self.closed = True
            self.lib.stop()


def enable(predictor, directory, *, mlp=False, grid_attention=False, blocks=False, batch=BATCH):
    """Prepare before fetching any tiles. Configuration errors must be visible."""
    import torch

    backend = predictor.onnx
    if predictor.config["model"]["backbone"] != "swin_small" or len(predictor.bands) != 4:
        raise SystemExit("--swin-attention needs a four-band Swin-Small checkpoint")
    if sys.platform != "win32":
        raise SystemExit("--swin-attention needs Windows DirectML")
    directory = Path(directory)
    if blocks:
        mlp = grid_attention = True
    files = ["swin.dll", "grid.dxil" if grid_attention else "attention.dxil"]
    if mlp:
        files.extend(["mlp0.dxil", "mlp1.dxil"])
    if blocks:
        files.append("qkv.dxil")
        files.extend(f"norm{width}.dxil" for width in (96, 192, 384, 768))
    if not all((directory / name).is_file() for name in files):
        raise SystemExit(
            "Build native/swin/build.ps1 and pass its output directory to --swin-attention"
        )
    with backend.lock:
        sample = torch.zeros(1, 4, 512, 512)
        graph = backend.graph_path(REGION, sample, ranked=True, sparse=True)
        try:
            backend.swin = Swin(
                directory,
                graph,
                backend.adapter,
                mlp=mlp,
                grid_attention=grid_attention,
                blocks=blocks,
                batch=batch,
            )
        except (AttributeError, OSError, ValueError, KeyError) as error:
            raise SystemExit(f"Cannot load --swin-attention build or model: {error}") from error
        except RuntimeError as error:
            print(f"Swin unavailable, using standard sparse DirectML: {error}", file=sys.stderr)
            return
        mode = "grid attention" if grid_attention else "attention"
        if blocks:
            mode = "native blocks"
        elif mlp:
            mode += " + MLP"
        print(f"Swin {mode} enabled on dml:{backend.adapter}, batch {batch}", file=sys.stderr)

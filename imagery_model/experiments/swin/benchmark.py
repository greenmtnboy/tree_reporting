"""Time whole-model inference on the same eight-window batches without competing for VRAM."""

import argparse
import ctypes as ct
import gc
import json
import os
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
import torch

from tree_predictions import bulk_predict as bulk
from tree_predictions import point_predict as point
from tree_predictions.swin_native import Swin


class GpuTime:
    """Per-process engine running time in Windows 100 ns units."""

    def __init__(self):
        self.pdh = ct.WinDLL("pdh.dll")
        self.query = ct.c_void_p()
        self.raw = (ct.c_longlong * 8)()
        self.counters = []
        self.check(self.pdh.PdhOpenQueryW(None, 0, ct.byref(self.query)))
        path = rf"\GPU Engine(pid_{os.getpid()}_*)\Running Time"
        buf = ct.create_unicode_buffer(65536)
        length = ct.c_uint32(len(buf))
        self.check(self.pdh.PdhExpandWildCardPathW(None, path, buf, ct.byref(length), 0))
        for key in buf[: length.value].split("\0"):
            if key.lower().endswith("_engtype_3d)\\running time"):
                counter = ct.c_void_p()
                self.check(self.pdh.PdhAddEnglishCounterW(self.query, key, 0, ct.byref(counter)))
                self.counters.append(counter)
        if not self.counters:
            raise RuntimeError(f"No GPU engine counters under {path}")

    @staticmethod
    def check(rc):
        if rc:
            raise RuntimeError(f"PDH error {rc & 0xFFFFFFFF:x}")

    def close(self):
        self.check(self.pdh.PdhCloseQuery(self.query))

    def read(self):
        self.check(self.pdh.PdhCollectQueryData(self.query))
        total = 0
        for c in self.counters:
            self.check(self.pdh.PdhGetRawCounterValue(c, None, self.raw))
            if (self.raw[0] & 0xFFFFFFFF) not in (0, 1):
                raise RuntimeError("Invalid GPU counter")
            total += self.raw[2]
        return total / 10000


class Replay:
    """Use the production block decoder on outputs from either native or stock execution."""

    def __init__(self, run, clock):
        self.run = run
        self.clock = clock
        self.times = []

    def __call__(self, tensor, region, *, ranked, sparse=False):
        if not ranked or not sparse or region != (30, 196):
            raise ValueError("Expected the ranked sparse path with no dense retries")
        x = tensor.contiguous().numpy()
        gpu = self.clock.read()
        start = time.perf_counter()
        result = self.run(x)
        wall = (time.perf_counter() - start) * 1000
        self.times.append([wall, self.clock.read() - gpu])
        return {k: torch.from_numpy(v) for k, v in result.items()}


def compare(ref, test, threshold):
    def index(rows):
        return {
            (pos, r["output_x"], r["output_y"]): r for pos, group in rows.items() for r in group
        }

    a, b = index(ref), index(test)
    pairs = [(a[k], b[k]) for k in a.keys() & b.keys()]
    answer = dict(
        count=len(b),
        reference_count=len(a),
        missing=len(a.keys() - b.keys()),
        extra=len(b.keys() - a.keys()),
    )

    def unmatched(rows, other):
        return [
            dict(
                tile=pos,
                x=x,
                y=y,
                score=rows[pos, x, y]["score"],
                genus=rows[pos, x, y]["genus_id"],
                species=rows[pos, x, y]["species_id"],
                crown_m=rows[pos, x, y]["crown_diameter_m"],
                dbh_in=rows[pos, x, y]["dbh_in"],
            )
            for pos, x, y in sorted(rows.keys() - other.keys())
        ]

    answer["reference_only"] = unmatched(a, b)
    answer["test_only"] = unmatched(b, a)
    answer["threshold_crossings"] = sum(
        (x["score"] >= threshold) != (y["score"] >= threshold) for x, y in pairs
    )
    for key in ("species_id", "genus_id", "species_top_ids"):
        answer[key] = sum(x[key] != y[key] for x, y in pairs)
    for key in ("score", "crown_diameter_m", "dbh_in", "species_confidence", "genus_confidence"):
        answer[key] = max((abs(x[key] - y[key]) for x, y in pairs), default=0)
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--blocks", type=int, default=11)
    parser.add_argument("--repeat", type=int, default=1)
    compare_modes = parser.add_mutually_exclusive_group()
    compare_modes.add_argument(
        "--mlp", action="store_true", help="Compare attention with and without fused MLPs"
    )
    compare_modes.add_argument(
        "--grid-attention",
        action="store_true",
        help="Compare the MLP runner with unpadded attention projections",
    )
    compare_modes.add_argument(
        "--native-blocks",
        action="store_true",
        help="Compare grid attention with full native Swin blocks",
    )
    compare_modes.add_argument(
        "--compare-native",
        type=Path,
        metavar="DIR",
        help="Compare a baseline native build in DIR with the native build in --work",
    )
    args = parser.parse_args()
    torch.set_num_threads(3)
    plan = json.loads(args.plan.read_text())
    if args.blocks < 1 or args.repeat < 1:
        parser.error("Use a positive number of blocks and repetitions")
    if plan["contextMarginPx"] != 64 or plan.get("modelReleaseSha256"):
        parser.error("Use a run checkpoint plan with a 64px margin")
    pred = point.Predictor(args.artifacts, plan["run"], plan["city"], "dml")
    if not point.supports_sparse_classification(pred, 64) or plan["blockTiles"] != 3:
        raise ValueError("Expected 512px Swin-Small blocks with a 64px margin")
    env, territory = point.city_boxes()
    inputs = []
    for unit in bulk.block_units(plan["tiles"], 3):
        if len(unit) != 9:
            continue
        wanted = {bulk.block_position(t, 3): (t["lat"], t["lon"]) for t in unit}
        block = point.fetch_block(
            pred,
            wanted,
            tiles=3,
            margin=64,
            artifacts=args.work,
            year=args.year,
            stac_url=plan["imagery"],
            city=plan["city"],
            envelopes=env,
            territory=territory,
            epsg_hint=plan["epsg"],
        )
        inputs.append((block.image, {pos: block.loaded[pos].chip_id for pos in wanted}))
        if len(inputs) == args.blocks:
            break
    if not inputs:
        raise ValueError("No complete 3x3 blocks")
    backend = pred.onnx
    if pred.config["model"]["backbone"] != "swin_small":
        raise ValueError("Expected the Swin-Small architecture")
    backend.cache_dir = args.work
    windows = point.context_windows(inputs[0][0], 512, 64)[:8].astype(np.float32)
    windows *= pred.input_scale
    sample = torch.from_numpy(windows).sub_(pred.mean).div_(pred.std).contiguous().numpy()
    source = backend.graph_path((30, 196), torch.from_numpy(sample), True, sparse=True)
    baseline = []
    results = []

    def measure(mode, reverse):
        runner = None
        native = mode in ("native", "baseline")
        if native or mode in ("shader", "mlp", "grid"):
            runner = Swin(
                args.compare_native if mode == "baseline" else args.work,
                source,
                backend.adapter,
                mlp=mode != "shader",
                grid_attention=native or mode == "grid",
                blocks=native,
            )
            run = runner.run
        else:
            opt = ort.SessionOptions()
            opt.enable_mem_pattern = False
            if mode == "static":
                opt.intra_op_num_threads = 1
                opt.add_free_dimension_override_by_name("n", 8)
            session = ort.InferenceSession(str(source), opt, providers=backend.providers)
            if session.get_providers()[0] != "DmlExecutionProvider":
                raise RuntimeError("DirectML required")
            keys = [k.name for k in session.get_outputs()]

            def run(x):
                return dict(zip(keys, session.run(keys, {"image": x}), strict=True))

        clock = None
        try:
            for _ in range(3):
                run(sample)
            clock = GpuTime()
            times = []
            for i in reversed(range(len(inputs))) if reverse else range(len(inputs)):
                image, chips = inputs[i]
                pred.onnx = Replay(run, clock)
                t = time.perf_counter()
                found = pred.predict_block(image, 64, chips, 0.1, sparse=True)
                block_ms = 1000 * (time.perf_counter() - t)
                if len(baseline) == i:
                    baseline.append(found)
                diff = compare(baseline[i], found, plan["runThreshold"])
                if diff["reference_count"] and not diff["count"]:
                    raise RuntimeError(f"{mode} lost all detections on block {i}")
                times.extend(pred.onnx.times)
                results.append(
                    dict(
                        mode=mode,
                        block=i,
                        reverse=reverse,
                        elapsed_ms=block_ms,
                        inference_ms=pred.onnx.times,
                        diff=diff,
                    )
                )
            checks = [r["diff"] for r in results[-len(inputs) :]]
            print(
                mode,
                {
                    k: sum(v[k] for v in checks)
                    for k in (
                        "count",
                        "missing",
                        "extra",
                        "species_top_ids",
                        "genus_id",
                        "threshold_crossings",
                    )
                },
            )
            print(
                mode,
                "elapsed and GPU ms per batch",
                np.mean(times, axis=0),
                "block ms",
                np.mean([r["elapsed_ms"] for r in results[-len(inputs) :]]),
                flush=True,
            )
            (args.work / "swin-results.json").write_text(json.dumps(results, indent=2))
        finally:
            pred.onnx = backend
            if runner is not None:
                runner.close()
            if clock is not None:
                clock.close()

    # Holding all three sessions can evict GPU allocations, distorting timings.
    for trial in range(args.repeat):
        modes = ["shader", "mlp"] if args.mlp else ["stock", "static", "shader"]
        if args.grid_attention:
            modes = ["mlp", "grid"]
        if args.native_blocks:
            modes = ["grid", "native"]
        if args.compare_native:
            modes = ["baseline", "native"]
        if trial % 2:
            modes.reverse()
        for mode in modes:
            measure(mode, bool(trial % 2))
            gc.collect()


if __name__ == "__main__":
    main()

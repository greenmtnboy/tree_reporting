"""Opt-in, constant-space metrics for a bulk prediction invocation."""

import json
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager, suppress

from tree_predictions.gpu_time import GpuTime


class PredictionProfile:
    def __init__(self):
        self.started = time.perf_counter()
        self.seconds = Counter()
        self.guard = threading.Lock()
        self.tiles = Counter()
        self.calls = 0
        self.last_end = None
        self.gpu = None
        self.gpu_seconds = None
        self.headroom = None
        self.loop_seconds = self.cpu_seconds = 0.0

    def timed(self, name, fn):
        """Accumulate elapsed worker seconds, including failed attempts."""
        def run(*args, **kwargs):
            start = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                elapsed = time.perf_counter() - start
                with self.guard:
                    self.seconds[name] += elapsed
        return run

    @contextmanager
    def model(self, lock):
        """The ONNX lock serializes both the model and these counters."""
        queued = time.perf_counter()
        with lock:
            acquired = time.perf_counter()
            self.calls += 1
            self.seconds["model_wait"] += acquired - queued
            if self.last_end is not None:
                self.seconds["model_gap"] += acquired - self.last_end
            try:
                yield
            finally:
                self.last_end = time.perf_counter()
                self.seconds["model"] += self.last_end - acquired

    def start_loop(self, backend, cleanup):
        if backend is not None:
            cleanup.callback(setattr, backend, "profile", backend.profile)
            backend.profile = self
            if sys.platform == "win32":
                try:
                    clock = GpuTime()
                    cleanup.callback(self._close_clock, clock)
                    self.baseline = clock.sample()
                    self.gpu = clock
                except (OSError, RuntimeError) as error:
                    print(f"GPU counters unavailable: {error}", file=sys.stderr)
        self.loop_start = time.perf_counter()
        self.cpu_start = time.process_time()

    @staticmethod
    def _close_clock(clock):
        with suppress(OSError, RuntimeError):
            clock.close()

    def end_loop(self, backend):
        self.loop_seconds = time.perf_counter() - self.loop_start
        self.cpu_seconds = time.process_time() - self.cpu_start
        if self.gpu is not None:
            try:
                # Parallel engines can overlap. Report the busiest one.
                deltas = [b - a for a, b in zip(self.baseline, self.gpu.sample(), strict=True)]
                if min(deltas) >= 0 and max(deltas) > 0:
                    self.gpu_seconds = max(deltas) / 1000
            except (OSError, RuntimeError, ValueError) as error:
                print(f"GPU counters unavailable: {error}", file=sys.stderr)
        if backend is not None and backend.swin is not None:
            self.capture_headroom(backend.swin)

    def capture_headroom(self, runner):
        with suppress(OSError, RuntimeError):
            self.headroom = runner.min_headroom_bytes()

    def report(self):
        elapsed = time.perf_counter() - self.started
        loop = self.loop_seconds
        ok = self.tiles["ok"]
        with self.guard:
            return {
                "tiles": dict(self.tiles),
                "elapsed_s": elapsed,
                "tiles_per_s": ok / elapsed if elapsed else 0,
                "loop_s": loop,
                "loop_tiles_per_s": ok / loop if loop else 0,
                "loop_cpu_s": self.cpu_seconds,
                "onnx_calls": self.calls,
                "stage_s": dict(self.seconds),
                "gpu_3d_s": self.gpu_seconds,
                "gpu_3d_pct": 100 * self.gpu_seconds / loop if self.gpu_seconds and loop else None,
                "min_local_headroom_mib": self.headroom / 2**20 if self.headroom is not None else None,
            }

    def emit(self):
        print("predict profile " + json.dumps(self.report()), file=sys.stderr)

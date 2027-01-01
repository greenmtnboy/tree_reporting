import threading
from contextlib import ExitStack
from types import SimpleNamespace

import pytest

from tree_predictions import prediction_profile as profiling


def test_model_gap_excludes_first_wait_and_counts_only_unlocked_time(monkeypatch):
    ticks = iter([0, 2, 3, 7, 9, 10, 15, 18])
    monkeypatch.setattr(profiling, "time", SimpleNamespace(perf_counter=lambda: next(ticks)))
    profile = profiling.PredictionProfile()
    lock = threading.Lock()
    with profile.model(lock):
        assert lock.locked()
    with pytest.raises(RuntimeError), profile.model(lock):
        raise RuntimeError("failed inference")
    assert not lock.locked()
    result = profile.report()
    assert result["onnx_calls"] == 2
    assert result["stage_s"] == {"model_wait": 2, "model": 9, "model_gap": 3}


@pytest.mark.parametrize("failure", [None, "open", "read"])
def test_busiest_engine_and_counter_failure_cleanup(monkeypatch, failure):
    closed = []

    class Clock:
        def __init__(self):
            if failure == "open":
                raise OSError("missing counters")
            self.samples = iter([[100, 350], [800, 950]])

        def sample(self):
            values = next(self.samples)
            if failure == "read" and values[0] == 800:
                raise RuntimeError("invalid GPU counter")
            return values

        def close(self):
            closed.append(True)

    ticks = iter([0, 1, 2, 3])
    monkeypatch.setattr(profiling, "time", SimpleNamespace(perf_counter=lambda: next(ticks), process_time=lambda: 0))
    monkeypatch.setattr(profiling, "sys", SimpleNamespace(platform="win32", stderr=None))
    monkeypatch.setattr(profiling, "GpuTime", Clock)
    backend = SimpleNamespace(profile=None, swin=SimpleNamespace(min_headroom_bytes=lambda: 3 * 2**30))
    profile = profiling.PredictionProfile()
    with ExitStack() as cleanup:
        profile.start_loop(backend, cleanup)
        assert backend.profile is profile
        profile.end_loop(backend)
    assert backend.profile is None
    assert closed == ([] if failure == "open" else [True])
    report = profile.report()
    assert report["min_local_headroom_mib"] == 3072
    if failure:
        assert report["gpu_3d_s"] is None and report["gpu_3d_pct"] is None
    else:
        assert report["gpu_3d_s"] == 0.7 and report["gpu_3d_pct"] == 70.0

import ctypes
import sys

import pytest

from tree_predictions import bulk_predict, windows_speed


def test_other_platforms_are_left_alone(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert windows_speed.disable_power_throttling() is False


def test_every_bulk_step_opts_out(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bulk_predict, "disable_power_throttling", lambda: calls.append(True))
    monkeypatch.setattr(bulk_predict, "predict", lambda args: 0)
    assert bulk_predict.main(["predict", "--out", str(tmp_path)]) == 0
    assert calls == [True]


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_windows_reports_throttling_off():
    assert windows_speed.disable_power_throttling()
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    state = (ctypes.c_ulong * 3)(1, 0, 0)
    handle = ctypes.c_void_p(kernel32.GetCurrentProcess())
    assert kernel32.GetProcessInformation(handle, 4, state, ctypes.sizeof(state))
    assert list(state)[1:] == [1, 0]  # we control the execution-speed bit, and it is off

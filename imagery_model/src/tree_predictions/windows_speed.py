"""Keep a long run off Windows' slow cores.

Windows 11 can throttle a process with no visible window (EcoQoS). On a CPU with
performance and efficiency cores it then runs on the efficiency cores alone,
and the GPU waits for imagery to be decoded.
"""

from __future__ import annotations

import sys

PROCESS_POWER_THROTTLING = 4  # PROCESS_INFORMATION_CLASS.ProcessPowerThrottling
EXECUTION_SPEED = 1  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED


def disable_power_throttling() -> bool:
    """Opt this process out of execution-speed throttling. True when Windows agreed."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class State(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

    # Taking control of the bit and leaving it clear turns throttling off;
    # ControlMask 0 would hand the choice back to Windows.
    state = State(1, EXECUTION_SPEED, 0)
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetProcessInformation.restype = wintypes.BOOL
        ok = kernel32.SetProcessInformation(
            kernel32.GetCurrentProcess(), PROCESS_POWER_THROTTLING, ctypes.byref(state), ctypes.sizeof(state))
    except (AttributeError, OSError) as error:  # Windows older than the call
        print(f"power throttling left on: {error}", file=sys.stderr)
        return False
    if not ok:
        print(f"power throttling left on: Windows error {ctypes.get_last_error()}", file=sys.stderr)
    return bool(ok)

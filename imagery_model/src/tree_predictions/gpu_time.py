"""Windows process counters shared with the Swin benchmark."""

import ctypes as ct
import os


class GpuTime:
    """Per-process engine running time in Windows 100 ns units."""

    def __init__(self):
        self.pdh = ct.WinDLL("pdh.dll")
        self.query = ct.c_void_p()
        self.raw = (ct.c_longlong * 8)()
        self.counters = []
        self.check(self.pdh.PdhOpenQueryW(None, 0, ct.byref(self.query)))
        try:
            self._open_counters()
        except BaseException:
            self.close()
            raise

    def _open_counters(self):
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
        return sum(self.sample())

    def sample(self):
        """Return each process 3D engine's cumulative milliseconds separately."""
        self.check(self.pdh.PdhCollectQueryData(self.query))
        values = []
        for c in self.counters:
            self.check(self.pdh.PdhGetRawCounterValue(c, None, self.raw))
            if (self.raw[0] & 0xFFFFFFFF) not in (0, 1):
                raise RuntimeError("Invalid GPU counter")
            values.append(self.raw[2] / 10000)
        return values

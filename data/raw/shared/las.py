"""A minimal LAS / LAZ point reader: the header, the CRS and the point fields
the LIDAR segment import needs, as numpy arrays.

NOT a uv inline script -- an importable module, like `shared.canopy`.

Our own code on purpose (no laspy, no PDAL): the format is a fixed header,
variable-length records (VLRs) and fixed-size point records, so a numpy
structured dtype reads every point format the surveys use.  LAZ is the one
part we do not write: its arithmetic coder is decompressed by `lazrs`, a
1.2 MB Rust wheel with no Python or system dependencies, a chunk of points at
a time so a 31M-point AHN sub-tile never sits in memory decompressed.

Formats handled: point data record formats 0-3 (LAS 1.2) and 6-8 (LAS 1.4),
uncompressed or LAZ, with the CRS from the OGC WKT VLR (LAS 1.4) -- every
survey file this project reads.  Anything else is refused by name.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# The fields every caller gets.  `gps_time` is adjusted standard GPS time
# where the file says so (global encoding bit 0), raw otherwise.
POINT_FIELDS = ("x", "y", "z", "classification", "number_of_returns", "gps_time", "red", "nir")

LAZ_USER_ID = b"laszip encoded"
LAZ_RECORD_ID = 22204
WKT_USER_ID = b"LASF_Projection"
WKT_RECORD_ID = 2112

# Point record layouts, without extra bytes (a record may be longer: the
# remainder is skipped through the dtype's itemsize).
_LEGACY = [("X", "<i4"), ("Y", "<i4"), ("Z", "<i4"), ("intensity", "<u2"),
           ("bits", "u1"), ("class_byte", "u1"), ("scan_angle_rank", "i1"),
           ("user_data", "u1"), ("point_source_id", "<u2")]
_GPS = [("gps_time", "<f8")]
_RGB = [("red", "<u2"), ("green", "<u2"), ("blue", "<u2")]
_EXTENDED = [("X", "<i4"), ("Y", "<i4"), ("Z", "<i4"), ("intensity", "<u2"),
             ("returns", "u1"), ("flags", "u1"), ("classification", "u1"),
             ("user_data", "u1"), ("scan_angle", "<i2"), ("point_source_id", "<u2"),
             ("gps_time", "<f8")]
LAYOUTS: dict[int, list[tuple[str, str]]] = {
    0: _LEGACY,
    1: _LEGACY + _GPS,
    2: _LEGACY + _RGB,
    3: _LEGACY + _GPS + _RGB,
    6: _EXTENDED,
    7: _EXTENDED + _RGB,
    8: _EXTENDED + _RGB + [("nir", "<u2")],
}


class LasError(ValueError):
    pass


@dataclass(frozen=True)
class Header:
    version: tuple[int, int]
    global_encoding: int
    point_format: int
    compressed: bool
    record_length: int
    point_count: int
    offset_to_points: int
    scale: tuple[float, float, float]
    offset: tuple[float, float, float]
    mins: tuple[float, float, float]
    maxs: tuple[float, float, float]
    wkt: str | None
    laz_vlr: bytes | None
    evlr_start: int

    @property
    def dtype(self) -> np.dtype:
        names, formats = zip(*LAYOUTS[self.point_format], strict=True)
        return np.dtype({"names": list(names), "formats": list(formats),
                         "itemsize": self.record_length})


def read_header(path: Path) -> Header:
    """The header and the VLRs (and LAS 1.4 EVLRs) this reader uses."""
    with path.open("rb") as f:
        head = f.read(375)
        if head[:4] != b"LASF":
            raise LasError(f"{path.name}: not a LAS file")
        major, minor = head[24], head[25]
        if (major, minor) not in ((1, 2), (1, 3), (1, 4)):
            raise LasError(f"{path.name}: LAS {major}.{minor} is not supported")
        global_encoding = struct.unpack_from("<H", head, 6)[0]
        header_size, offset_to_points, n_vlrs = struct.unpack_from("<HII", head, 94)
        raw_format = head[104]
        record_length = struct.unpack_from("<H", head, 105)[0]
        legacy_count = struct.unpack_from("<I", head, 107)[0]
        scale = struct.unpack_from("<3d", head, 131)
        offset = struct.unpack_from("<3d", head, 155)
        max_x, min_x, max_y, min_y, max_z, min_z = struct.unpack_from("<6d", head, 179)
        evlr_start, n_evlrs, count = 0, 0, legacy_count
        if (major, minor) == (1, 4):
            evlr_start, n_evlrs, count = struct.unpack_from("<QIQ", head, 235)
        compressed = bool(raw_format & 0x80)
        point_format = raw_format & 0x3F
        if point_format not in LAYOUTS:
            raise LasError(f"{path.name}: point format {point_format} is not supported")
        names, formats = zip(*LAYOUTS[point_format], strict=True)
        if record_length < np.dtype(list(zip(names, formats, strict=True))).itemsize:
            raise LasError(f"{path.name}: record length {record_length} is short for format {point_format}")

        records: list[tuple[bytes, int, bytes]] = []
        f.seek(header_size)
        for _ in range(n_vlrs):
            vh = f.read(54)
            user_id = vh[2:18].rstrip(b"\0")
            record_id, length = struct.unpack_from("<HH", vh, 18)
            records.append((user_id, record_id, f.read(length)))
        if n_evlrs:
            f.seek(evlr_start)
            for _ in range(n_evlrs):
                eh = f.read(60)
                user_id = eh[2:18].rstrip(b"\0")
                record_id = struct.unpack_from("<H", eh, 18)[0]
                length = struct.unpack_from("<Q", eh, 20)[0]
                records.append((user_id, record_id, f.read(length)))

    wkt = next((d.rstrip(b"\0").decode("utf-8", "replace") for u, r, d in records
                if u == WKT_USER_ID and r == WKT_RECORD_ID), None)
    laz_vlr = next((d for u, r, d in records if u == LAZ_USER_ID and r == LAZ_RECORD_ID), None)
    if compressed and laz_vlr is None:
        raise LasError(f"{path.name}: compressed points without a laszip VLR")
    return Header(
        version=(major, minor), global_encoding=global_encoding, point_format=point_format,
        compressed=compressed, record_length=record_length, point_count=int(count),
        offset_to_points=offset_to_points, scale=scale, offset=offset,
        mins=(min_x, min_y, min_z), maxs=(max_x, max_y, max_z), wkt=wkt, laz_vlr=laz_vlr,
        evlr_start=int(evlr_start),
    )


def check_complete(path: Path) -> None:
    """Refuse a file shorter than its header says, as a dropped download is:
    DC's tile endpoint sends no Content-Length, so a stream cut short saves a
    file that only fails later, at the memmap.  A compressed file's length is
    not in its header; the decompressor refuses a short one."""
    header = read_header(path)
    if header.compressed:
        return
    needed = header.offset_to_points + header.point_count * header.record_length
    size = path.stat().st_size
    if size < needed:
        raise LasError(f"{path.name}: {size} bytes, but the header needs {needed}: truncated")


def _raw_chunks(path: Path, header: Header, chunk: int) -> Iterator[np.ndarray]:
    """The point records, *chunk* at a time, as the format's structured dtype."""
    dtype = header.dtype
    if not header.compressed:
        points = np.memmap(path, dtype=dtype, mode="r", offset=header.offset_to_points,
                           shape=(header.point_count,))
        for start in range(0, header.point_count, chunk):
            yield np.asarray(points[start:start + chunk])
        return
    import lazrs

    with path.open("rb") as f:
        f.seek(header.offset_to_points)
        decompressor = lazrs.ParLasZipDecompressor(f, header.laz_vlr)
        left = header.point_count
        while left:
            n = min(chunk, left)
            buffer = bytearray(n * header.record_length)
            decompressor.decompress_many(buffer)
            yield np.frombuffer(buffer, dtype=dtype, count=n)
            left -= n


def read_points(path: Path, chunk: int = 2_000_000) -> Iterator[dict[str, np.ndarray]]:
    """POINT_FIELDS for every point, *chunk* points at a time, in metres (or
    whatever the CRS's unit is) after scale and offset."""
    header = read_header(path)
    sx, sy, sz = header.scale
    ox, oy, oz = header.offset
    extended = header.point_format >= 6
    names = set(header.dtype.names)
    for raw in _raw_chunks(path, header, chunk):
        n = len(raw)
        if extended:
            classification = raw["classification"]
            returns = raw["returns"] >> 4
        else:
            classification = raw["class_byte"] & 0x1F
            returns = (raw["bits"] >> 3) & 0x07
        yield {
            "x": raw["X"] * sx + ox,
            "y": raw["Y"] * sy + oy,
            "z": raw["Z"] * sz + oz,
            "classification": classification.astype(np.uint8),
            "number_of_returns": returns.astype(np.uint8),
            "gps_time": raw["gps_time"].astype(np.float64) if "gps_time" in names else np.zeros(n),
            "red": raw["red"].astype(np.uint16) if "red" in names else np.zeros(n, np.uint16),
            "nir": raw["nir"].astype(np.uint16) if "nir" in names else np.zeros(n, np.uint16),
        }

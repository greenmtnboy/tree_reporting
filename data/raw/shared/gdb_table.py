"""Read one table of a zipped Esri File Geodatabase as it downloads.

NOT a uv inline script -- a regular importable module.

Luxembourg publishes its LIDAR trees only as multi-gigabyte zips of a single
deflated table, which no range request can read a part of, and the cloud
worker has neither the disk to unpack one nor GDAL.  A `.gdbtable` is a flat
run of length-prefixed rows after a field list, so it can be decoded from the
front as the bytes arrive, holding one chunk at a time.

Only what such a table uses is understood: numbers, strings, GUIDs and a point
geometry.  Anything else raises rather than being misread.  The layout is the
one reverse-engineered at https://github.com/rouault/dump_gdbtable/wiki/FGDB-Spec.
"""

from __future__ import annotations

import struct
import sys
import time
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

NUMBERS = {0: struct.Struct("<h"), 1: struct.Struct("<i"), 2: struct.Struct("<f"), 3: struct.Struct("<d"),
           5: struct.Struct("<d")}
STRINGS = (4, 12)
GUIDS = (10, 11)
OBJECT_ID, GEOMETRY = 6, 7
INT = struct.Struct("<i")
READ_BYTES = 1 << 20


@dataclass(frozen=True)
class Field:
    name: str
    kind: int
    nullable: bool


@dataclass(frozen=True)
class Table:
    """The field list, and how the geometry's integers become coordinates."""

    rows: int  # as the header counts them, deleted rows left out
    fields: tuple[Field, ...]
    x_origin: float
    y_origin: float
    xy_scale: float
    wkt: str


def zip_entry_chunks(url: str, member_suffix: str, *, attempts: int = 6) -> Iterator[bytes]:
    """The bytes of the zip member ending in *member_suffix*, inflated as they
    download.  A dropped connection resumes where it stopped; the member's
    length and CRC are checked at the end."""
    import zipfile

    import requests

    from shared.boundary import RangedFile
    from shared.point_clouds import USER_AGENT

    with zipfile.ZipFile(RangedFile(url)) as archive:
        found = [i for i in archive.infolist() if i.filename.endswith(member_suffix)]
    # A geodatabase's system tables have the same extension; the data is the largest.
    if not found:
        raise ValueError(f"{url} has no member ending in {member_suffix}")
    entry = max(found, key=lambda i: i.file_size)
    if entry.compress_type != zipfile.ZIP_DEFLATED:
        raise ValueError(f"{entry.filename}: compression {entry.compress_type} is not deflate")

    def get(start: int, end: int):
        response = requests.get(url, stream=True, timeout=(30, 300),
                                headers={"User-Agent": USER_AGENT, "Range": f"bytes={start}-{end}"})
        response.raise_for_status()
        if response.status_code != 206:
            raise ValueError(f"{url} ignored a range request")
        return response

    with get(entry.header_offset, entry.header_offset + 29) as response:
        name_len, extra_len = struct.unpack("<HH", response.content[26:30])
    position = entry.header_offset + 30 + name_len + extra_len
    end = position + entry.compress_size
    inflate = zlib.decompressobj(-zlib.MAX_WBITS)
    size = crc = failures = 0
    while position < end:
        try:
            with get(position, end - 1) as response:
                for block in response.iter_content(READ_BYTES):
                    position += len(block)
                    failures = 0
                    data = inflate.decompress(block)
                    size += len(data)
                    crc = zlib.crc32(data, crc)
                    yield data
        except (OSError, requests.RequestException) as error:
            failures += 1
            if failures == attempts:
                raise
            print(f"{url}: {error}; resuming at {position}", file=sys.stderr)
            time.sleep(5 * failures)
    data = inflate.flush()
    size += len(data)
    crc = zlib.crc32(data, crc)
    if data:
        yield data
    if size != entry.file_size or crc != entry.CRC:
        raise RuntimeError(f"{entry.filename}: {size} of {entry.file_size} bytes, or a bad checksum")


def _varuint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, at
        shift += 7


def read_header(data: bytes) -> tuple[Table, int] | None:
    """The table's description and where its first row starts; None while
    *data* does not reach that far."""
    if len(data) < 44:
        return None
    rows = INT.unpack_from(data, 4)[0]
    start = struct.unpack_from("<q", data, 32)[0]
    if len(data) < start + 4 or len(data) < start + 4 + INT.unpack_from(data, start)[0]:
        return None
    size, _version, flags, count = struct.unpack_from("<iiIh", data, start)
    has_z, has_m = bool(flags >> 31 & 1), bool(flags >> 30 & 1)
    at = start + 14
    fields, geometry = [], None
    for _ in range(count):
        length = data[at]
        name = data[at + 1:at + 1 + 2 * length].decode("utf-16le")
        at += 1 + 2 * length
        at += 1 + 2 * data[at]  # the alias
        kind = data[at]
        at += 1
        if kind == OBJECT_ID:
            at += 2
            nullable = False
        elif kind == GEOMETRY:
            nullable = bool(data[at + 1] & 1)
            wkt_len = struct.unpack_from("<H", data, at + 2)[0]
            wkt = data[at + 4:at + 4 + wkt_len].decode("utf-16le")
            at += 4 + wkt_len
            system = data[at]
            geometry = (*struct.unpack_from("<3d", data, at + 1), wkt)
            # Origin and scale of x/y, then of m and z where the system has
            # them; a tolerance for each; the extent.
            extras = bool(system & 2) + bool(system & 4)
            at += 1 + 24 + 16 * extras + 8 + 8 * extras + 32 + 16 * has_z + 16 * has_m
            grids = struct.unpack_from("<I", data, at + 1)[0]
            at += 5 + 8 * grids
        elif kind in STRINGS:
            nullable = bool(data[at + 4] & 1) if kind == 4 else bool(data[at + 1] & 1)
            at += 6 + data[at + 5] if kind == 4 else 2
        elif kind in GUIDS:
            nullable = bool(data[at + 1] & 1)
            at += 2
        elif kind in NUMBERS:
            nullable = bool(data[at + 1] & 1)
            at += 3 + data[at + 2]
        else:
            raise ValueError(f"field {name}: type {kind} is not read here")
        fields.append(Field(name, kind, nullable))
    if at != start + 4 + size or geometry is None:
        raise ValueError("the table's field list is not laid out as expected")
    return Table(rows, tuple(fields), *geometry), at


def _row(table: Table, row: bytes, keep: Callable[[float, float], bool]) -> dict | None:
    """One row as {field: value}, its point as `x` and `y` (None without one);
    None when *keep* refuses the point, before its other fields are read."""
    nullable = sum(f.nullable for f in table.fields)
    at = (nullable + 7) // 8
    bit = 0
    out: dict = {"x": None, "y": None}
    for field in table.fields:
        if field.kind == OBJECT_ID:
            continue
        if field.nullable:
            null = row[bit >> 3] >> (bit & 7) & 1
            bit += 1
            if null:
                if field.kind != GEOMETRY:
                    out[field.name] = None
                continue
        if field.kind in NUMBERS:
            number = NUMBERS[field.kind]
            out[field.name] = number.unpack_from(row, at)[0]
            at += number.size
        elif field.kind in GUIDS:
            out[field.name] = row[at:at + 16].hex()
            at += 16
        else:
            length, at = _varuint(row, at)
            if field.kind == GEOMETRY:
                shape, p = _varuint(row, at)
                if shape not in (1, 9, 11, 21):
                    raise ValueError(f"geometry type {shape} is not a point")
                x, p = _varuint(row, p)
                y, p = _varuint(row, p)
                if x and y:  # 0 is an empty point
                    out["x"] = (x - 1) / table.xy_scale + table.x_origin
                    out["y"] = (y - 1) / table.xy_scale + table.y_origin
                    if not keep(out["x"], out["y"]):
                        return None
            else:
                out[field.name] = row[at:at + length].decode("utf-8")
            at += length
    if at != len(row):
        raise ValueError(f"a row of {len(row)} bytes was read as {at}")
    return out


def iter_point_rows(chunks: Iterable[bytes], keep: Callable[[float, float], bool]) -> Iterator[dict]:
    """Every row of a point table whose point *keep* accepts, and every row
    without a point, for the caller to place or refuse.  Raises unless the
    stream held as many rows as the table says it has."""
    buffer = b""
    header = None
    table, at, seen = None, 0, 0
    for chunk in chunks:
        buffer = buffer[at:] + chunk if at else buffer + chunk
        at = 0
        if table is None:
            header = read_header(buffer)
            if header is None:
                continue
            table, at = header
        end = len(buffer)
        while at + 4 <= end:
            length = INT.unpack_from(buffer, at)[0]
            if at + 4 + abs(length) > end:
                break
            if length > 0:  # negative is a deleted row's space
                row = _row(table, buffer[at + 4:at + 4 + length], keep)
                seen += 1
                if row is not None:
                    yield row
            at += 4 + abs(length)
    if table is None or seen != table.rows:
        raise RuntimeError(f"read {seen} rows of {table.rows if table else 'a table with no header'}")

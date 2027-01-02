"""The streamed File Geodatabase reader (shared/gdb_table.py), and the
Luxembourg LIDAR layer read through it, over a table built here byte by byte."""

from __future__ import annotations

import io
import struct
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared import canopy, gdb_table  # noqa: E402

COLUMNS = ("crown_mean", "luref_x", "luref_y", "tree_height", "tree_uuid")
X_ORIGIN, Y_ORIGIN, SCALE = -5543400.0, -15424900.0, 10000.0


def varuint(value: int) -> bytes:
    out = b""
    while value > 127:
        out += bytes([value & 127 | 128])
        value >>= 7
    return out + bytes([value])


def text(value: str) -> bytes:
    return bytes([len(value)]) + value.encode("utf-16le")


def table(rows: list[dict | int], count: int | None = None) -> bytes:
    """A point table of COLUMNS; an int is a deleted row's space."""
    wkt = "LUREF".encode("utf-16le")
    fields = text("OBJECTID") + text("") + bytes([6, 4, 2])
    fields += text("SHAPE") + text("") + bytes([7, 0, 7]) + struct.pack("<H", len(wkt)) + wkt + bytes([7])
    fields += struct.pack("<3d", X_ORIGIN, Y_ORIGIN, SCALE) + struct.pack("<4d", -1e5, 1e4, -1e5, 1e4)
    fields += struct.pack("<3d", 1e-3, 1e-3, 1e-3) + struct.pack("<4d", 0, 0, 1, 1) + struct.pack("<2d", 0, 1)
    fields += bytes([0]) + struct.pack("<I", 1) + struct.pack("<d", 9.0)
    for name in COLUMNS:
        fields += text(name) + text("") + bytes([4]) + struct.pack("<i", 2048) + bytes([5, 0])
    flags = 1 << 31 | 3 << 8 | 1
    fields = struct.pack("<iIh", 4, flags, len(COLUMNS) + 2) + fields
    body = b""
    for row in rows:
        if isinstance(row, int):
            body += struct.pack("<i", -row) + bytes(row)
            continue
        nulls, values = 0, b""
        for bit, name in enumerate(("point", *COLUMNS)):
            value = row.get(name)
            if value is None:
                nulls |= 1 << bit
                continue
            if name == "point":
                data = varuint(9) + varuint(round((value[0] - X_ORIGIN) * SCALE) + 1)
                data += varuint(round((value[1] - Y_ORIGIN) * SCALE) + 1) + varuint(1)
            else:
                data = value.encode()
            values += varuint(len(data)) + data
        body += struct.pack("<i", 1 + len(values)) + bytes([nulls]) + values
    n = sum(isinstance(r, dict) for r in rows) if count is None else count
    return struct.pack("<4i3q", 3, n, 2000, 5, 0, 0, 40) + struct.pack("<i", len(fields)) + fields + body


def tree(key: str, x: float, y: float, height="12.5", radius="3.25", *, point=True) -> dict:
    return {"point": (x, y) if point else None, "crown_mean": radius, "luref_x": str(x), "luref_y": str(y),
            "tree_height": height, "tree_uuid": f"tree_{key}"}


def everything(x, y):
    return True


@pytest.mark.parametrize("size", [1, 7, 10_000])
def test_rows_are_the_same_however_the_stream_is_cut(size):
    data = table([tree("a", 76000.5, 75000.25), 30, tree("b", 77000, 75500, point=False)])
    cut = (data[i:i + size] for i in range(0, len(data), size))
    a, b = gdb_table.iter_point_rows(cut, everything)
    assert (a["x"], a["y"]) == pytest.approx((76000.5, 75000.25))
    assert a["tree_height"] == "12.5" and a["tree_uuid"] == "tree_a"
    assert b["x"] is None and b["luref_x"] == "77000"


def test_a_refused_point_is_counted_and_not_returned():
    data = table([tree("a", 76000, 75000), tree("b", 90000, 75000)])
    assert [r["tree_uuid"] for r in gdb_table.iter_point_rows([data], lambda x, y: x < 80000)] == ["tree_a"]


def test_a_table_cut_short_raises():
    data = table([tree("a", 76000, 75000), tree("b", 76001, 75000)])
    with pytest.raises(RuntimeError, match="read 1 rows of 2"):
        list(gdb_table.iter_point_rows([data[:-5]], everything))


def test_a_dropped_download_resumes_where_it_stopped(monkeypatch):
    import requests

    from shared import boundary

    member = bytes(range(256)) * 400
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("t.gdb/a00000001.gdbtable", b"system")
        archive.writestr("t.gdb/a00000009.gdbtable", member)
    data = packed.getvalue()
    drops = [True]

    class Response:
        status_code = 206

        def __init__(self, span):
            start, end = map(int, span.removeprefix("bytes=").split("-"))
            self.content = data[start:end + 1]

        def raise_for_status(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def iter_content(self, _size):
            yield self.content[:100]
            if drops:
                drops.pop()
                raise requests.ConnectionError("dropped")
            yield self.content[100:]

    monkeypatch.setattr(requests, "get", lambda url, headers, **_: Response(headers["Range"]))
    monkeypatch.setattr(boundary, "RangedFile", lambda url: io.BytesIO(data))
    monkeypatch.setattr(gdb_table.time, "sleep", lambda _: None)
    assert b"".join(gdb_table.zip_entry_chunks("u", ".gdbtable")) == member
    assert not drops


def read_layer(monkeypatch, rows):
    monkeypatch.setattr(gdb_table, "zip_entry_chunks", lambda url, suffix: [table(rows)])
    (layer,) = canopy.CANOPY_LAYERS["LULUX"]
    return canopy.fetch_layer_segments(layer).to_pylist()


def test_luxembourg_crowns_are_read_once_in_metres(monkeypatch):
    rows = read_layer(monkeypatch, [
        tree("a", 76500, 75000), tree("a", 76500, 75000),  # published twice
        tree("b", 76600, 75000, point=False),
        tree("c", 60000, 75000),  # outside the city
        tree("d", 60000, 75000, point=False),
    ])
    assert [r["segment_id"] for r in rows] == ["LU_ACT_2024-a", "LU_ACT_2024-b"]
    first = rows[0]
    assert (first["height_m"], first["radius_m"], first["survey_year"]) == (12.5, 3.25, 2024)
    assert 49.56 < first["latitude"] < 49.66 and 6.06 < first["longitude"] < 6.21


def test_one_id_on_two_crowns_raises(monkeypatch):
    with pytest.raises(RuntimeError, match="two different crowns"):
        read_layer(monkeypatch, [tree("a", 76500, 75000), tree("a", 76500, 75000, height="20")])


def test_luxembourg_is_staged_for_review_only():
    assert "LULUX" in canopy.canopy_owners() and "LULUX" not in canopy.lookup_owners()

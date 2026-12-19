"""LIDAR crowns grown from point clouds: shared/las.py and shared/point_clouds.py.

A synthetic tile is written as a real LAS 1.4 file (our reader reads it the
way it reads a DC tile), reduced to its canopy height cells, and grown into
crowns, so what is checked is what a `lidar-*` and `lidar-segments-*` job would stage.
"""

from __future__ import annotations

import struct
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

from shared import point_clouds as pcl  # noqa: E402
from shared.canopy import POINT_CLOUD_SURVEYS  # noqa: E402
from shared.las import check_complete, read_header, read_points  # noqa: E402

DC = POINT_CLOUD_SURVEYS["DC_LIDAR_2024"]
AHN = POINT_CLOUD_SURVEYS["NL_AHN5_2023"]
GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc)
SHIFT = (395000.0, 141000.0)


def adjusted_gps(day: datetime) -> float:
    return (day - GPS_EPOCH).total_seconds() - 1e9


def write_las(path: Path, x, y, z, cls, gps, wkt: str) -> Path:
    """A LAS 1.4 point format 6 file with an OGC WKT VLR."""
    scale, offset = (0.01, 0.01, 0.01), (float(np.floor(x.min())), float(np.floor(y.min())), 0.0)
    dtype = np.dtype([("X", "<i4"), ("Y", "<i4"), ("Z", "<i4"), ("intensity", "<u2"), ("returns", "u1"),
                      ("flags", "u1"), ("classification", "u1"), ("user_data", "u1"), ("scan_angle", "<i2"),
                      ("point_source_id", "<u2"), ("gps_time", "<f8")])
    points = np.zeros(len(x), dtype)
    points["X"] = np.round((x - offset[0]) / scale[0])
    points["Y"] = np.round((y - offset[1]) / scale[1])
    points["Z"] = np.round((z - offset[2]) / scale[2])
    points["returns"] = 0x11
    points["classification"] = cls
    points["gps_time"] = gps
    wkt_bytes = wkt.encode() + b"\0"
    vlr = struct.pack("<H16sHH32s", 0, b"LASF_Projection", 2112, len(wkt_bytes), b"") + wkt_bytes
    head = bytearray(375)
    head[0:4] = b"LASF"
    struct.pack_into("<H", head, 6, 0x11)  # adjusted GPS time; WKT CRS
    head[24], head[25] = 1, 4
    struct.pack_into("<HII", head, 94, 375, 375 + len(vlr), 1)
    head[104] = 6
    struct.pack_into("<HI", head, 105, dtype.itemsize, 0)
    struct.pack_into("<3d", head, 131, *scale)
    struct.pack_into("<3d", head, 155, *offset)
    struct.pack_into("<6d", head, 179, x.max(), x.min(), y.max(), y.min(), z.max(), z.min())
    struct.pack_into("<QIQ", head, 235, 0, 0, len(x))
    path.write_bytes(bytes(head) + vlr + points.tobytes())
    return path


def crown_points(rng, cx, cy, height, radius, cls, step=0.25):
    xs, ys = np.meshgrid(np.arange(cx - radius, cx + radius, step), np.arange(cy - radius, cy + radius, step))
    d = np.hypot(xs - cx, ys - cy)
    inside = d <= radius
    z = height * (1 - 0.6 * (d[inside] / radius) ** 2) + rng.normal(0, 0.05, inside.sum())
    return xs[inside], ys[inside], z, np.full(inside.sum(), cls)


@pytest.fixture(scope="module")
def tile(tmp_path_factory) -> Path:
    from pyproj import CRS

    rng = np.random.default_rng(0)
    gx, gy = np.meshgrid(np.arange(0, 80, 0.5), np.arange(0, 80, 0.5))
    ground = (gx.ravel(), gy.ravel(), np.full(gx.size, 10.0), np.full(gx.size, 2))
    parts = [ground, crown_points(rng, 30, 30, 28, 5, 5), crown_points(rng, 42, 30, 22, 4, 5)]
    # A lamp post: tall, but well under AREA_MIN_M2.
    parts.append((np.array([60.0, 60.1]), np.array([60.0, 60.0]), np.array([28.0, 28.0]), np.array([5, 5])))
    # A roof is never read.
    bx, by = np.meshgrid(np.arange(60, 70, 0.5), np.arange(10, 20, 0.5))
    parts.append((bx.ravel(), by.ravel(), np.full(bx.size, 35.0), np.full(bx.size, 6)))
    x, y, z, c = (np.concatenate(v) for v in zip(*parts, strict=True))
    gps = np.full(len(x), adjusted_gps(datetime(2024, 3, 1, 15, tzinfo=timezone.utc)))
    return write_las(tmp_path_factory.mktemp("las") / "t.las", x + SHIFT[0], y + SHIFT[1], z,
                     c.astype(np.uint8), gps, CRS("EPSG:2804").to_wkt())


def core(margin=0.0):
    return (SHIFT[0] - margin, SHIFT[1] - margin, SHIFT[0] + 80 + margin, SHIFT[1] + 80 + margin)


def dc_tile(path: Path) -> pcl.Tile:
    return pcl.Tile("t", "", core(), (SHIFT[0] + 40, SHIFT[1] + 40))


# --- the reader -----------------------------------------------------------------


def test_the_reader_reads_what_was_written(tile):
    header = read_header(tile)
    assert header.version == (1, 4) and header.point_format == 6 and not header.compressed
    assert "Maryland" in header.wkt
    chunks = list(read_points(tile, chunk=10_000))
    assert sum(len(c["x"]) for c in chunks) == header.point_count
    first = chunks[0]
    assert first["x"][0] == pytest.approx(SHIFT[0], abs=0.01) and first["z"][0] == pytest.approx(10.0)
    assert set(np.concatenate([c["classification"] for c in chunks])) == {2, 5, 6}
    assert set(first["number_of_returns"]) == {1}


def test_a_file_that_is_not_las_is_refused(tmp_path):
    bad = tmp_path / "x.las"
    bad.write_bytes(b"NOPE" + bytes(400))
    with pytest.raises(ValueError, match="not a LAS file"):
        read_header(bad)


def test_a_truncated_tile_is_refused(tile, tmp_path):
    """DC's tile endpoint sends no Content-Length, so a dropped stream saves
    a short file; the memmap would fail on it much later."""
    check_complete(tile)
    short = tmp_path / "short.las"
    short.write_bytes(tile.read_bytes()[:-1000])
    with pytest.raises(ValueError, match="truncated"):
        check_complete(short)


def test_a_download_the_check_refuses_is_fetched_again(tile, tmp_path, monkeypatch):
    import requests

    whole = tile.read_bytes()
    bodies = [whole[:-1000], whole]

    class Response:
        def __init__(self, body):
            self.body = body
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            pass

        def iter_content(self, size):
            yield self.body

    monkeypatch.setattr(requests, "get", lambda *a, **k: Response(bodies.pop(0)))
    monkeypatch.setattr(pcl.time, "sleep", lambda s: None)
    path = pcl.download("https://example.invalid/t.las", tmp_path / "t.las", check=check_complete)
    assert path.read_bytes() == whole and not bodies


# --- the canopy height model -----------------------------------------------------


@pytest.fixture(scope="module")
def chm(tile):
    return pcl.tile_chm(tile, DC, dc_tile(tile))


def test_the_canopy_is_over_the_ground_and_the_roof_is_not_read(chm):
    assert chm.flown == ("2024-03-01", "2024-03-01")
    assert 175 <= chm.chm_dm.max() <= 190
    assert chm.chm_dm.min() >= 20
    # Nothing over the roof (x 60-70, y 10-20).
    x, y = chm.ix * pcl.CELL_M - SHIFT[0], chm.iy * pcl.CELL_M - SHIFT[1]
    assert not ((x >= 60) & (x < 70) & (y >= 10) & (y < 20)).any()


def test_a_tile_of_another_years_vegetation_is_refused(tile, tmp_path):
    from pyproj import CRS

    pts = next(read_points(tile, chunk=10**7))
    gps = np.full(len(pts["x"]), adjusted_gps(datetime(2022, 4, 1, tzinfo=timezone.utc)))
    other = write_las(tmp_path / "old.las", pts["x"], pts["y"], pts["z"], pts["classification"], gps,
                      CRS("EPSG:2804").to_wkt())
    with pytest.raises(ValueError, match="belongs to another survey"):
        pcl.tile_chm(other, DC, dc_tile(other))


def test_a_tile_in_another_crs_is_refused(tile, tmp_path):
    from pyproj import CRS

    pts = next(read_points(tile, chunk=10**7))
    other = write_las(tmp_path / "rd.las", pts["x"], pts["y"], pts["z"], pts["classification"], pts["gps_time"],
                      CRS("EPSG:28992").to_wkt())
    with pytest.raises(ValueError, match="expected EPSG:2804"):
        pcl.tile_chm(other, DC, dc_tile(other))


def test_cells_outside_the_core_are_left_to_the_neighbour(tile):
    inner = pcl.Tile("t", "", (SHIFT[0], SHIFT[1], SHIFT[0] + 36, SHIFT[1] + 80), (0, 0))
    half = pcl.tile_chm(tile, DC, inner)
    assert (half.ix * pcl.CELL_M < SHIFT[0] + 36).all()
    assert 0 < len(half.ix) < len(pcl.tile_chm(tile, DC, dc_tile(tile)).ix)


def test_gaps_fill_from_coarser_copies():
    a = np.full((9, 9), np.nan, np.float32)
    a[0, 0], a[8, 8] = 1.0, 3.0
    filled = pcl.fill_gaps(a)
    assert not np.isnan(filled).any()
    assert filled[0, 0] == 1.0 and filled[8, 8] == 3.0


# --- crowns ------------------------------------------------------------------------


def crowns_of(chm, survey=DC):
    cells = {"ix": chm.ix, "iy": chm.iy, "chm_dm": chm.chm_dm}
    windows = sorted({(int(a) // pcl.WINDOW_CELLS, int(b) // pcl.WINDOW_CELLS) for a, b in zip(chm.ix, chm.iy, strict=True)})
    return pcl.survey_segments(survey, lambda bounds: cells, windows)


def test_one_crown_per_tree_and_no_pole(chm):
    found = crowns_of(chm)
    assert len(found["segment_id"]) == 2
    order = np.argsort(found["height_m"])[::-1]
    heights = np.array(found["height_m"])[order]
    radii = np.array(found["radius_m"])[order]
    assert 17 <= heights[0] <= 18.5 and 11 <= heights[1] <= 12.5
    assert 3.5 <= radii[0] <= 5.5 and 2.5 <= radii[1] <= 4.5
    assert all(i.startswith("DC_LIDAR_2024-") for i in found["segment_id"])


def test_a_crown_is_grown_once_across_windows(chm):
    """A window keeps the crowns whose top is inside it, so a crown on a
    window's edge is in exactly one window's output."""
    cells = {"ix": chm.ix, "iy": chm.iy, "chm_dm": chm.chm_dm}
    # Split the scene at x = 36 m (between the trees' tops at 30 and 42) into two halves.
    split = int((SHIFT[0] + 36) / pcl.CELL_M)
    margin = int(pcl.MARGIN_M / pcl.CELL_M)
    lo_y, hi_y = int(SHIFT[1] / pcl.CELL_M), int((SHIFT[1] + 80) / pcl.CELL_M)
    out = []
    for keep in [(int(SHIFT[0] / pcl.CELL_M), lo_y, split, hi_y), (split, lo_y, int((SHIFT[0] + 80) / pcl.CELL_M), hi_y)]:
        bounds = (keep[0] - margin, keep[1] - margin, keep[2] + margin, keep[3] + margin)
        grid = pcl.chm_window(cells, bounds)
        out += pcl.window_segments(grid, (bounds[0], bounds[3] - 1), keep, DC)["segment_id"].tolist()
    assert len(out) == len(set(out)) == 2


def test_two_batches_holding_a_seam_cell_keep_the_taller():
    cells = {"ix": np.array([10, 10]), "iy": np.array([5, 5]), "chm_dm": np.array([30, 80], np.int16)}
    grid = pcl.chm_window(cells, (0, 0, 20, 20))
    assert grid[19 - 5, 10] == pytest.approx(8.0)


def test_staged_batches_grow_the_same_segments(chm, tmp_path, monkeypatch):
    """What lidar-segments-{code} does: every staged batch downloaded, its
    windows collected one batch at a time, and each window grown from the
    cells all batches hold."""
    import dataclasses

    import pyarrow as pa
    import pyarrow.parquet as pq
    from shared.canopy import LIDAR_STAGED_THROUGH

    survey = dataclasses.replace(DC, batches=3)
    split = chm.ix < int((SHIFT[0] + 36) / pcl.CELL_M)
    staged = LIDAR_STAGED_THROUGH[survey.label]
    files = {}
    for batch, keep in enumerate([split, ~split, np.zeros(len(chm.ix), bool)]):
        ix, iy = chm.ix[keep], chm.iy[keep]
        files[batch] = tmp_path / f"staged_{batch}.parquet"
        pq.write_table(pa.table({
            "cell": pa.array(ix.astype(np.int64) * pcl.CELL_STRIDE + iy, pa.int64()),
            "window": pa.array(pcl.window_of(ix, iy), pa.int64()),
            "chm_dm": pa.array(chm.chm_dm[keep], pa.int16()),
            "staged_through": pa.array([staged] * int(keep.sum()), pa.timestamp("us", tz="UTC")),
        }), files[batch])

    def fake_download(url, path, *args, **kwargs):
        batch = int(url.rsplit("_", 1)[1].split(".")[0])
        path.write_bytes(files[batch].read_bytes())
        return path

    monkeypatch.setattr(pcl, "download", fake_download)
    table = pcl.staged_survey_segments(survey)
    assert table.num_rows == 2
    assert sorted(table.column("segment_id").to_pylist()) == sorted(crowns_of(chm)["segment_id"])


# --- tiles and batches ----------------------------------------------------------------


def test_ahn_subtiles_follow_the_geotiles_grid():
    # 25GN1 spans RD x 120000-125000, y 481250-487500 (its _01.txt header).
    assert pcl.ahn_subtile(120500, 487000)[0] == "25GN1_01"
    assert pcl.ahn_subtile(124900, 481300)[0] == "25GN1_25"
    assert pcl.ahn_subtile(121500, 487000) == ("25GN1_02", (121000.0, 486250.0, 122000.0, 487500.0))
    assert pcl.ahn_subtile(120500, 486000)[0] == "25GN1_06"
    assert pcl.ahn_subtile(-50000, 100000) is None


def test_batches_cover_every_tile_once():
    tiles = [pcl.Tile(f"t{i}", "", None, (float(i % 7), float(i // 7))) for i in range(100)]
    got = [t.name for b in range(AHN.batches) for t in pcl.batch_tiles(AHN, b, tiles)]
    assert sorted(got) == sorted(t.name for t in tiles)
    with pytest.raises(ValueError):
        pcl.batch_tiles(AHN, AHN.batches, tiles)


def test_window_and_cell_keys_round_trip():
    ix, iy = np.array([241000, 241999, 242000]), np.array([974000, 975999, 976000])
    w = pcl.window_of(ix, iy)
    assert list(w // pcl.WINDOW_STRIDE) == [120, 120, 121]
    assert list(w % pcl.WINDOW_STRIDE) == [487, 487, 488]
    cell = ix.astype(np.int64) * pcl.CELL_STRIDE + iy
    assert list(cell // pcl.CELL_STRIDE) == list(ix) and list(cell % pcl.CELL_STRIDE) == list(iy)

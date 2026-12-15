"""The Overture water cache, offline: the tile grid, the clip into the tree
blocks' cells, the guards, latest.json and a city's read back. The S3 read and
the upload are exercised by a real dry run, not here."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

import duckdb
import pytest

RAW = Path(__file__).resolve().parents[1]
DATA = RAW.parent
sys.path.insert(0, str(DATA / "context"))
sys.path.insert(0, str(DATA / "world"))

import overture_water as ow  # noqa: E402
import publish_blocks as pb  # noqa: E402
from publish_homepage import PublishError  # noqa: E402
from shared.city_registry import CITY_BOUNDS  # noqa: E402

BOSTON = (-71.0589, 42.3601)


def features_sql(rows: list[tuple[str, str, str, int | None]]) -> str:
    """A stand-in for the S3 read: (type, id, WKT, depth) rows in COLUMNS order."""
    values = ", ".join(
        f"('{kind}', '{fid}', 'lake', 'lake', 'Pond {fid}', false, false, 0, NULL, "
        f"{'NULL' if depth is None else depth}, 'OpenStreetMap', ST_GeomFromText('{wkt}'))"
        for kind, fid, wkt, depth in rows
    )
    return (f"SELECT * FROM (VALUES {values}) AS v(overture_type, id, subtype, class, name, is_salt, "
            "is_intermittent, level, wikidata, depth, dataset, geometry)")


def box_wkt(west: float, south: float, east: float, north: float) -> str:
    return f"POLYGON(({west} {south}, {east} {south}, {east} {north}, {west} {north}, {west} {south}))"


def test_cells_are_the_tree_blocks():
    con = duckdb.connect()
    for lon, lat in (BOSTON, (151.2, -33.87), (4.9, 52.37), (-179.9, 0.0)):
        x, y = pb.tile_sql(str(lon), str(lat), pb.BLOCK_ZOOM)
        assert con.execute(f"SELECT {x}, {y}").fetchone() == ow.tile_of(lon, lat, ow.BLOCK_ZOOM)
    assert ow.BLOCK_ZOOM == pb.BLOCK_ZOOM


def test_tile_bounds_round_trip():
    x, y = ow.tile_of(*BOSTON, ow.TILE_ZOOM)
    west, south, east, north = ow.tile_bounds(x, y, ow.TILE_ZOOM)
    assert west <= BOSTON[0] < east and south <= BOSTON[1] < north
    assert ow.tile_of((west + east) / 2, (south + north) / 2, ow.TILE_ZOOM) == (x, y)


def test_every_city_is_covered():
    tiles = set(ow.coverage())
    for code in CITY_BOUNDS:
        assert {ow.tile_of_key(k) for k in ow.city_keys(code)} <= tiles, code


def test_read_groups_partition_the_tiles():
    tiles = ow.coverage()
    groups = ow.read_groups(tiles)
    assert sorted(t for g in groups.values() for t in g) == tiles


def build(tmp_path: Path, rows) -> tuple[Path, dict]:
    con = ow.connect(remote=False)
    x, y = ow.tile_of(*BOSTON, ow.TILE_ZOOM)
    out = tmp_path / "release"
    tiles = ow.build_tiles(con, "2026-11-18.0", [(x, y)], out, read=lambda release, box: features_sql(rows))
    return out, tiles


def test_a_feature_is_cut_into_the_cells_it_crosses(tmp_path):
    cx, cy = ow.tile_of(*BOSTON, ow.BLOCK_ZOOM)
    west, south, east, north = ow.tile_bounds(cx, cy, ow.BLOCK_ZOOM)
    mid_lat = (south + north) / 2
    inside = box_wkt(west + 0.001, south + 0.001, west + 0.002, south + 0.002)
    across = box_wkt(east - 0.001, mid_lat, east + 0.001, mid_lat + 0.001)
    edge = box_wkt(east, mid_lat, east + 0.001, mid_lat + 0.001)
    river = f"LINESTRING({east - 0.001} {mid_lat}, {east + 0.001} {mid_lat})"
    far = box_wkt(10, 10, 11, 11)
    out, tiles = build(tmp_path, [("water", "a", inside, None), ("water", "b", across, None),
                                  ("water", "c", edge, None), ("water", "r", river, None),
                                  ("bathymetry", "d", across, 50), ("water", "z", far, None)])
    (name, entry), = tiles.items()
    assert entry["rows"] == {"water": 6, "bathymetry": 2}
    assert entry["datasets"] == ["OpenStreetMap"]
    key = cx * 2 ** ow.BLOCK_ZOOM + cy
    rows = duckdb.connect().execute(
        f"LOAD spatial; SELECT block_key, id, ST_GeometryType(geometry) FROM read_parquet('{out / name}') "
        "ORDER BY block_key, overture_type, id").fetchall()
    assert [r[:2] for r in rows] == [
        (key, "d"), (key, "a"), (key, "b"), (key, "r"),
        (key + 2 ** ow.BLOCK_ZOOM, "d"), (key + 2 ** ow.BLOCK_ZOOM, "b"),
        (key + 2 ** ow.BLOCK_ZOOM, "c"), (key + 2 ** ow.BLOCK_ZOOM, "r"),
    ]
    assert {r[1]: r[2] for r in rows if r[0] == key}["r"] in ("LINESTRING", "MULTILINESTRING")


def test_fetch_dissolves_a_citys_pieces(tmp_path):
    cx, cy = ow.tile_of(*BOSTON, ow.BLOCK_ZOOM)
    west, south, east, north = ow.tile_bounds(cx, cy, ow.BLOCK_ZOOM)
    across = box_wkt(east - 0.001, south + 0.001, east + 0.001, south + 0.002)
    out, tiles = build(tmp_path, [("water", "b", across, None)])
    manifest = ow.build_manifest("2026-11-18.0", tiles, "2026-12-15T00:00:00+00:00")
    sql = ow.fetch_sql((out / "manifest.json").as_posix(), manifest, "USBOS")
    con = ow.connect(remote=False)
    (fid, area), = con.execute(f"SELECT id, ST_Area(geometry) FROM ({sql})").fetchall()
    assert fid == "b" and area == pytest.approx(0.002 * 0.001, rel=1e-6)
    assert len(con.execute(ow.fetch_sql((out / "m.json").as_posix(), manifest, "USBOS", pieces=True)).fetchall()) == 2


def test_fetch_refuses_a_city_not_cached():
    with pytest.raises(PublishError):
        ow.fetch_sql("https://x/m.json", {"release": "r", "tiles": {}}, "USBOS")


def manifest(release: str, water: int, bathymetry: int, names=("tiles/8-1-1.parquet",)) -> dict:
    tiles = {n: {"rows": {"water": water, "bathymetry": bathymetry}, "datasets": [], "bytes": 1, "sha256": ""}
             for n in names}
    return ow.build_manifest(release, tiles, "2026-12-15T00:00:00+00:00")


def test_a_release_losing_a_quarter_of_a_type_is_refused():
    before = manifest("2026-10-21.0", 100, 100)
    ow.validate(manifest("2026-11-18.0", 80, 100), before)
    with pytest.raises(PublishError, match="bathymetry"):
        ow.validate(manifest("2026-11-18.0", 100, 70), before)
    ow.validate(manifest("2026-11-18.0", 100, 70), before, force=True)
    with pytest.raises(PublishError):
        ow.validate(manifest("2026-11-18.0", 0, 0), None)


def test_new_tiles_do_not_count_against_the_previous_release():
    before = manifest("2026-10-21.0", 100, 100)
    ow.validate(manifest("2026-11-18.0", 100, 100, names=("tiles/8-1-1.parquet", "tiles/8-2-2.parquet")), before)


def test_latest_keeps_every_release_newest_first():
    latest = ow.merge_latest(None, manifest("2026-10-21.0", 1, 1))
    latest = ow.merge_latest(latest, manifest("2026-11-18.0", 2, 2))
    latest = ow.merge_latest(latest, manifest("2026-10-21.0", 3, 3))
    assert latest["release"] == "2026-11-18.0"
    assert [r["release"] for r in latest["releases"]] == ["2026-11-18.0", "2026-10-21.0"]
    assert latest["releases"][1]["rows"] == {"water": 3, "bathymetry": 3}
    assert latest["manifest"].endswith(f"{ow.PREFIX}/2026-11-18.0/manifest.json")


def test_the_job_calls_the_script():
    jobs = tomllib.loads((DATA / "trilogy.toml").read_text(encoding="utf-8"))["cloud"]["job"]
    job = next(j for j in jobs if j["key"] == "context-overture-water")
    assert job["operation"] == "run" and job.get("schedule")
    text = (DATA / job["entrypoint"]).read_text(encoding="utf-8")
    assert re.search(r"^call `\./context/overture_water\.py`;", text, re.M)

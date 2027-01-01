"""The world tiles' wiring (docs/WORLD_TILES.md): the tile model, every
city's read-back model and their jobs are what tools/sync_tiles.py writes, and
together they keep the published contract. What a tile does with its rows is
test_tile_build.py.
"""

from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))
sys.path.insert(0, str(RAW_DIR / "tools"))

import sync_tiles  # noqa: E402
from shared.ingest import CITY_TERRITORY, MUNICIPAL_DATA_SOURCES, PREDICTED_DATA_SOURCES  # noqa: E402
from shared.tile_build import TILE_COLUMNS, TileInputs  # noqa: E402
from shared.world_tiles import MARGIN, tile_bounds, tiles_of_boxes  # noqa: E402
from test_cloud_jobs import jobs_by_key  # noqa: E402


@pytest.fixture(scope="module")
def world() -> sync_tiles.World:
    return sync_tiles.World(sync_tiles.load_all())


@pytest.fixture(scope="module")
def planned() -> dict[Path, str]:
    return sync_tiles.planned()


def test_the_generated_files_are_current(planned):
    stale = sorted(str(p.relative_to(RAW_DIR.parent)) for p, text in planned.items()
                   if not p.exists() or p.read_text(encoding="utf-8") != text)
    assert not stale[:10], f"{len(stale)} stale; run tools/sync_cities.py (it runs sync_tiles.py)"
    assert not sync_tiles.leftovers(planned), "a tile or city file nothing plans; run tools/sync_tiles.py"


def test_every_city_is_read_back_from_its_tiles(world):
    assert {c.code for c in world.cities} == set(MUNICIPAL_DATA_SOURCES)
    for city in world.cities:
        assert world.city_tiles[city.code], f"{city.code} touches no tile"
        for tile in world.city_tiles[city.code]:
            assert city.code in world.tiles[tile].sources, f"{tile} does not read {city.code}'s sources"


def test_a_tile_reads_every_city_whose_ground_reaches_it(world):
    """A source row within MARGIN of the tile must be in the tile's read, or a
    prediction beside the city's edge is never absorbed."""
    for code, boxes in CITY_TERRITORY.items():
        for tile in tiles_of_boxes(boxes, margin=MARGIN):
            if tile in world.tiles:
                assert code in world.tiles[tile].sources, (tile, code)


def test_the_tile_argument_round_trips(world):
    for inputs in list(world.tiles.values())[:50]:
        assert TileInputs.parse(inputs.argument()) == inputs


def test_every_tile_and_city_has_its_job(world):
    jobs = jobs_by_key()
    # One entry stands for every tile job: `trilogy cloud sync` runs
    # tile_jobs.preql and makes a job of each row, its columns the parameters.
    entry = jobs["tile-{x}-{y}"]
    assert entry["entrypoint"] == "raw/tile.preql"
    assert entry["schedule"] == sync_tiles.TILE_SCHEDULE
    assert entry["memory_mb"] == sync_tiles.TILE_MEMORY
    assert (RAW_DIR.parent / entry["for_each"]) == sync_tiles.TILE_JOBS
    assert f"file `./{sync_tiles.TILE_ROWS.name}`" in sync_tiles.TILE_JOBS.read_text(encoding="utf-8")
    with sync_tiles.TILE_ROWS.open(encoding="utf-8", newline="") as handle:
        rows = {(int(r["x"]), int(r["y"])): r for r in csv.DictReader(handle)}
    assert set(rows) == set(world.tiles)
    tile_jobs = sync_tiles.tile_jobs(world)
    for tile, inputs in world.tiles.items():
        row = rows[tile]
        key = "tile-" + inputs.name.removeprefix("z11_").replace("_", "-")
        job = tile_jobs[key]
        # The key is the job's identity on the platform: it must not move.
        assert key == f"tile-{row['x']}-{row['y']}"
        assert TileInputs.parse(row["inputs"]) == inputs
        assert job["parameters"] == {"x": row["x"], "y": row["y"], "inputs": row["inputs"]}
        large = (set(PREDICTED_DATA_SOURCES) | {"INPNQ"}) & set(inputs.sources)
        assert job["memory_mb"] == (sync_tiles.TILE_MEMORY_PREDICTED if large else sync_tiles.TILE_MEMORY)
        assert row["memory_mb"] == (str(sync_tiles.TILE_MEMORY_PREDICTED) if large else "")
    for city in world.cities:
        city_job, source_job = jobs.get(f"city-{city.lc}"), jobs.get(f"source-{city.lc}")
        assert source_job and source_job["entrypoint"] == f"raw/{city.lc}/{city.slug}_tree_info.preql"
        assert city_job and city_job["entrypoint"] == f"raw/{city.lc}/{city.slug}_tree_city.preql"
        assert city_job["schedule"] == sync_tiles.TILE_SCHEDULE


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_the_city_model_publishes_only_sources(code: str, world):
    """The hand-written model writes {code}_tree_source and no prediction or
    LIDAR height: the tile adds those, and a city reading them too would
    count them twice. (An inventory's own `height_m` is a source column.)"""
    city = world.by_code[code]
    text = sync_tiles.source_model(city).read_text(encoding="utf-8")
    assert f"partial datasource {city.slug}_tree_source extends published_tree_info (" in text
    assert f"trees/{city.lc}_tree_source_v{{data_version}}.parquet" in text
    assert f"trees/{city.lc}_tree_info_v" not in text
    for gone in ("predicted_tree_info", "tree_height;", "height_crown_radius_m", "canopy_height"):
        assert gone not in text, f"{code} still reads {gone}"


@pytest.mark.parametrize("code", sorted(MUNICIPAL_DATA_SOURCES))
def test_the_read_back_keeps_the_contract(code: str, world):
    """{code}_tree_info_v2 keeps its name and every column it had: the base
    columns, the city's own extras, and heights where a survey covers it."""
    city = world.by_code[code]
    text = (city.path.parent / f"{city.slug}_tree_city.preql").read_text(encoding="utf-8")
    assert f"trees/{city.lc}_tree_info_v{{data_version}}.parquet" in text
    assert f"where city = '{code}'" in text
    columns = sync_tiles.contract_columns(city)
    nullable = "?species," in sync_tiles.target_lines(city)
    expected = tuple("?species" if c == "species" and nullable else c for c in sync_tiles.BASE)
    assert tuple(columns[:len(sync_tiles.BASE)]) == expected
    assert "?height_m" in columns
    assert ("?height_crown_radius_m" in columns) == sync_tiles.has_heights(code)
    for column in columns:
        assert f"    {column},\n" in text, f"{code}'s read-back does not write {column}"


def test_every_contract_column_is_a_tile_column():
    """Each column a city file writes, by its concept (the right of any `:`)."""
    lines = [*sync_tiles.BASE, *sync_tiles.EXTRAS.values(), "?height_crown_radius_m"]
    for line in lines:
        concept = line.split(":")[-1].strip().lstrip("?")
        assert concept in TILE_COLUMNS, line


def test_tiles_are_bounded(world):
    for (x, y) in list(world.tiles)[:20]:
        south, north, west, east = tile_bounds(x, y)
        assert south < north and west < east

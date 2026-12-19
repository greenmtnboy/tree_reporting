"""Tree height from LIDAR canopy surveys: raw/tree_height.preql, shared/canopy.py,
and the wiring a city needs to take part.

The same three silent drifts as the position correction (test_position_grid.py):
the grid constants in two places, a city that imports the model with no
staged table, and a staging model with no job.  Plus the two rules that are
this feature's own: the rasteriser gives each cell to one crown, and an
absorbed prediction lends its height where nothing else in the cluster found
a crown.

The model's own SQL is run over fixture rows, so what is checked is what a
refresh would publish.
"""

from __future__ import annotations

import csv
import math
import re
import sys
from pathlib import Path

import pyarrow as pa
import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = RAW_DIR.parent
sys.path.insert(0, str(RAW_DIR))

from shared.canopy import (  # noqa: E402
    CANOPY_LAYERS,
    CANOPY_STAGED_THROUGH,
    CANOPY_STAGED_WITH,
    SEGMENT_SCHEMA,
    SEGMENT_TABLE_SCHEMA,
    LIDAR_STAGED_THROUGH,
    POINT_CLOUD_SURVEYS,
    RADIUS_MAX_M,
    RADIUS_MIN_M,
    CanopyLayer,
    build_segment_table,
    build_height_table,
    canopy_owners,
    crown_radius_ft,
    segment_staging_name,
    height_staging_name,
    lookup_sources,
)
from shared.ingest import SNAP_CELL_LAT_DEG, SNAP_CELL_LON_DEG, snap_cell_for  # noqa: E402
from test_cloud_jobs import jobs_by_key, statements  # noqa: E402
from test_data_sources import city_models  # noqa: E402


# Boston, a block of Commonwealth Ave; metres to degrees at this latitude.
LAT0, LON0 = 42.35, -71.08
M_LAT = 1 / 111320.0
M_LON = 1 / (111320.0 * math.cos(math.radians(LAT0)))


def at(east_m: float, north_m: float) -> tuple[float, float]:
    """(lat, lon) a given offset from the origin."""
    return LAT0 + north_m * M_LAT, LON0 + east_m * M_LON


def test_the_tiles_and_the_builder_agree_on_the_cell():
    """A tile looks each tree up on the grid the tables are built on
    (shared/tile_build.py); test_tile_build.py runs the lookup."""
    from shared.tile_build import CANOPY_CELL_LAT_DEG, CANOPY_CELL_LON_DEG, CANOPY_LON_STRIDE, canopy_url

    assert (CANOPY_CELL_LAT_DEG, CANOPY_CELL_LON_DEG) == (SNAP_CELL_LAT_DEG, SNAP_CELL_LON_DEG)
    lat, lon = at(3, 4)
    assert (math.floor(lon / CANOPY_CELL_LON_DEG) * CANOPY_LON_STRIDE
            + math.floor(lat / CANOPY_CELL_LAT_DEG)) == snap_cell_for(lat, lon)
    assert canopy_url("USBOS").endswith("/staging/" + height_staging_name("USBOS"))


# --- the rasteriser -----------------------------------------------------------


def crowns(*rows) -> pa.Table:
    """(id, east_m, north_m, height_m, radius_m) -> a SEGMENT_SCHEMA table."""
    cols = {name: [] for name in SEGMENT_SCHEMA.names}
    for segment_id, east, north, height, radius in rows:
        lat, lon = at(east, north)
        cols["segment_id"].append(segment_id)
        cols["segment_source"].append("TEST_LIDAR")
        cols["survey_year"].append(2024)
        cols["latitude"].append(lat)
        cols["longitude"].append(lon)
        cols["height_m"].append(height)
        cols["radius_m"].append(radius)
    return pa.table(cols, schema=SEGMENT_SCHEMA)


@pytest.fixture(scope="module")
def raster() -> dict[int, dict]:
    table = build_height_table(
        "USBOS",
        crowns(
            ("big", 0, 0, 20.0, 6.0),
            # a small crown whose centroid sits inside the big one's circle
            ("small", 4, 0, 8.0, 2.0),
            ("far", 50, 0, 12.0, 3.0),
            ("tiny", 100, 0, 6.0, 0.2),
            ("stand", 200, 0, 25.0, 60.0),
            ("hedge", 300, 0, 1.0, 3.0),
        ),
    )
    return {row["canopy_cell"]: row for row in table.to_pylist()}


def crown_at(raster, east, north):
    row = raster.get(snap_cell_for(*at(east, north)))
    return row and row["canopy_crown_id"]


def test_a_point_under_a_crown_gets_its_height(raster):
    row = raster[snap_cell_for(*at(-3, 1))]
    assert row["canopy_crown_id"] == "big" and row["canopy_height_m"] == 20.0


def test_open_ground_has_no_row(raster):
    assert crown_at(raster, 25, 0) is None


def test_overlap_goes_to_the_relatively_nearer_crown(raster):
    # 4.2 m from big (0.70 of its radius) and 0.2 m from small: small
    assert crown_at(raster, 4.2, 0) == "small"
    # 2.5 m from big (0.42) and 1.5 m from small (0.75): big, though small's centroid is nearer
    assert crown_at(raster, 2.5, 0) == "big"


def test_a_tiny_crown_still_covers_its_neighbourhood(raster):
    assert crown_at(raster, 100 + RADIUS_MIN_M * 0.6, 0) == "tiny"


def test_a_merged_stand_is_capped(raster):
    assert crown_at(raster, 200 + RADIUS_MAX_M * 0.8, 0) == "stand"
    assert crown_at(raster, 200 + RADIUS_MAX_M * 1.5, 0) is None


def test_implausible_heights_are_dropped(raster):
    assert crown_at(raster, 300, 0) is None


@pytest.mark.parametrize(
    "kind, value, radius",
    [
        ("radius", 10.0, 10.0),
        ("diameter", 40.0, 20.0),  # DC's LIDAR trees publish a crown width
        ("area", math.pi * 100.0, 10.0),  # DC's street trees, a crown area
        ("area", 0.0, 0.0),
    ],
)
def test_each_radius_kind_reads_as_a_radius(kind, value, radius):
    layer = CanopyLayer("T", None, "h", "r", "point", 2022, radius_kind=kind)
    assert crown_radius_ft(layer, value) == pytest.approx(radius)


def test_one_row_per_cell(raster):
    assert len(raster) == len(set(raster))


# --- the wiring ---------------------------------------------------------------


def height_cities() -> list[str]:
    """The cities whose published file carries LIDAR heights (tools/sync_tiles.py)."""
    sys.path.insert(0, str(RAW_DIR / "tools"))
    from sync_tiles import has_heights

    return sorted(code for code in city_models() if has_heights(code))


def test_surveyed_and_staging_agree():
    owners = set(canopy_owners())
    assert set(height_cities()) == owners | set(CANOPY_STAGED_WITH)
    assert set(CANOPY_STAGED_WITH.values()) <= owners, "a city reads a table nothing builds"
    assert not set(CANOPY_STAGED_WITH) & owners, "a city both builds a table and reads another's"
    assert set(CANOPY_STAGED_THROUGH) == owners, "every owner's crowns need a watermark"
    assert set(LIDAR_STAGED_THROUGH) == set(POINT_CLOUD_SURVEYS), "every point cloud needs a watermark"


def test_the_staging_models_are_current():
    """tools/sync_canopy.py writes the staging models and their jobs."""
    sys.path.insert(0, str(RAW_DIR / "tools"))
    import sync_canopy

    files = sync_canopy.planned()
    stale = [p.name for p, text in files.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    assert not stale and not sync_canopy.leftovers(files), (
        f"run `uv run tools/sync_canopy.py`: {stale + [p.name for p in sync_canopy.leftovers(files)]}"
    )


@pytest.mark.parametrize("code", canopy_owners())
def test_every_owner_stages_its_crowns_before_its_lookup(code: str):
    lower = code.lower()
    model = statements(DATA_DIR / "canopy_staging" / f"{lower}_lidar_segment_staging.preql")
    assert "file `./segment_rows.py`" in model and f"where segment_city = '{code}';" in model
    assert segment_staging_name(code) in model
    job = jobs_by_key().get(f"lidar-segments-{lower}")
    assert job and job["entrypoint"] == f"canopy_staging/{lower}_lidar_segment_staging.preql"
    # The lookup names the segment table by the datasource name lidar-segments-{code} writes.
    lookup = statements(DATA_DIR / "canopy_staging" / f"{lower}_canopy_staging.preql")
    assert f"root datasource {lower}_lidar_segments (" in lookup and f"datasource {lower}_lidar_segments (" in model
    assert lookup_sources(code), f"{code}'s lookup reads no survey"


@pytest.mark.parametrize("label", sorted(POINT_CLOUD_SURVEYS))
def test_every_point_cloud_batch_has_a_job(label: str):
    survey = POINT_CLOUD_SURVEYS[label]
    by_key = jobs_by_key()
    for batch in range(survey.batches):
        key = f"lidar-chm-{label.lower().replace('_', '-')}-{batch:02d}"
        assert key in by_key, f"{label} batch {batch} has no {key} job"
        assert not by_key[key].get("schedule"), "a point-cloud batch is fired by hand"


def test_dc_heights_come_from_the_2024_flight():
    """DDOT's 2022 crowns stay in the segment table for review, out of the lookup."""
    assert lookup_sources("USWAS") == ("DC_UFD_LIDAR", "DC_LIDAR_2024")
    assert {layer.label for layer in CANOPY_LAYERS["USWAS"]} >= {"DC_LIDAR_2022"}


def test_the_crown_table_holds_every_survey(monkeypatch):
    import shared.canopy as canopy

    def layer(source):
        return pa.table({"segment_id": [f"{source.label}-1"], "segment_source": [source.label],
                         "survey_year": [source.survey_year], "latitude": [38.9], "longitude": [-77.0],
                         "height_m": [10.0], "radius_m": [3.0]}, schema=SEGMENT_SCHEMA)

    def grown(survey):
        return pa.table({"segment_id": [f"{survey.label}-1-2", f"{survey.label}-3-4"],
                         "segment_source": [survey.label] * 2, "survey_year": [survey.year] * 2,
                         "latitude": [38.9, 38.91], "longitude": [-77.0, -77.01],
                         "height_m": [12.0, 20.0], "radius_m": [3.0, 5.0]}, schema=SEGMENT_SCHEMA)

    monkeypatch.setattr(canopy, "fetch_layer_segments", layer)
    table = build_segment_table("USWAS", point_cloud_segments=grown)
    assert table.schema == SEGMENT_TABLE_SCHEMA
    assert set(table.column("city").to_pylist()) == {"USWAS"}
    assert sorted(table.column("segment_source").to_pylist()) == [
        "DC_LIDAR_2022", "DC_LIDAR_2024", "DC_LIDAR_2024", "DC_UFD_LIDAR"]
    assert dict(zip(table.column("segment_source").to_pylist(), table.column("survey_year").to_pylist()))[
        "DC_LIDAR_2024"] == 2024


def test_a_survey_with_no_crowns_fails_the_table(monkeypatch):
    import shared.canopy as canopy

    monkeypatch.setattr(canopy, "fetch_layer_segments", lambda source: SEGMENT_SCHEMA.empty_table())
    with pytest.raises(RuntimeError, match="contributed no segments"):
        build_segment_table("USBOS")


@pytest.mark.parametrize("code", sorted({*canopy_owners(), *CANOPY_STAGED_WITH}))
def test_a_height_city_is_fully_wired(code: str):
    lower = code.lower()
    city_file = next((RAW_DIR / lower).glob("*_tree_city.preql")).read_text(encoding="utf-8")
    target = city_file.split(f"_tree_info (", 1)[1].split("\n)", 1)[0]
    assert "?height_m," in target and "?height_crown_radius_m," in target
    # Every tile over the city reads the table that covers it.
    owner = CANOPY_STAGED_WITH.get(code, code)
    tiles = re.findall(r"tiles/(z11_\d+_\d+)_v\{data_version\}\.parquet`,?\n", city_file)
    assert tiles
    with (RAW_DIR / "tiles.csv").open(encoding="utf-8", newline="") as rows:
        inputs = {row["inputs"].split("|")[0]: row["inputs"] for row in csv.DictReader(rows)}
    for tile in tiles:
        assert re.fullmatch(rf"{tile}\|[A-Z,]*\|[A-Z,]*{owner}[A-Z,]*", inputs[tile]), f"{tile} does not read {owner}'s table"
    if code in CANOPY_STAGED_WITH:
        return
    staging = DATA_DIR / "canopy_staging" / f"{lower}_canopy_staging.preql"
    assert staging.exists(), f"{code} has no canopy staging model"
    staging_text = statements(staging)
    assert "file `./canopy_height_rows.py`" in staging_text
    assert f"where city = '{code}';" in staging_text
    assert height_staging_name(code) in staging_text
    job = jobs_by_key().get(f"canopy-{lower}")
    assert job, f"{code} has no canopy-{lower} job; nothing would ever rebuild its lookup"
    assert job["entrypoint"] == f"canopy_staging/{lower}_canopy_staging.preql"


def test_the_height_consumers_list_every_height_city():
    """tree_height_source.preql's file list must name every height city.

    It is how the predictions (and through them the map) reach `height_m`,
    and the height model is fitted on what it reads. A city missing from it
    keeps its LIDAR heights in its own parquet and nowhere else.
    """
    source = statements(RAW_DIR / "tree_height_source.preql")
    listed = sorted(code.upper() for code in re.findall(r"/trees/(\w+)_tree_info_v\{data_version\}\.parquet", source))
    assert listed == height_cities()


def test_layer_segments_read_field_names_in_any_case(monkeypatch):
    """Boston's portal answers OBJECTID, Height and Radius as `objectid`,
    `height` and `radius`; a case-sensitive read keeps no segment."""
    from shared import canopy

    boston = CANOPY_LAYERS["USBOS"][0]
    page = [{"attributes": {"objectid": 7, "height": "32.99", "radius": 1.85}, "geometry": {"x": -71.06, "y": 42.36}}]
    monkeypatch.setattr(canopy, "iter_features", lambda *a, **k: iter([page]))
    table = canopy.fetch_layer_segments(boston)
    assert table.column("segment_id").to_pylist() == ["BOSTON_LIDAR_2024-7"]
    assert table.column("height_m").to_pylist() == [pytest.approx(10.06, abs=0.01)]

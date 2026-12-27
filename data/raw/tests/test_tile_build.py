"""Settling one world tile (shared/tile_build.py, docs/WORLD_TILES.md).

Run over fixture parquets: a source file standing in for a city's
`{code}_tree_source_v2.parquet`, staged prediction records, and a canopy
table. What is checked is what a tile publishes:

* a prediction beside a source tree is absorbed, and lends it nothing;
* a lone prediction publishes as its own one-row cluster;
* two predictions side by side stay two trees;
* a source tree just past the tile's edge still absorbs a prediction inside it,
  and is not published by this tile;
* a prediction in no city that publishes predictions belongs to no city;
* every row, source or prediction, takes the crown over its own position;
* an OSM tree two cities list is published by the one it stands in.
"""

from __future__ import annotations

import math
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW_DIR))

from shared.ingest import dedup_cell_degrees  # noqa: E402
from shared.tile_build import (  # noqa: E402
    CANOPY_CELL_LAT_DEG,
    CANOPY_CELL_LON_DEG,
    CANOPY_LON_STRIDE,
    TILE_SCHEMA,
    Tally,
    TileInputs,
    prediction_name,
    prediction_rows,
    prediction_table,
    settle,
)
from shared.world_tiles import (  # noqa: E402
    MARGIN,
    ZOOM,
    inside,
    parse_tile,
    tile_bounds,
    tile_name,
    tile_of,
    tiles_of_boxes,
)

duckdb = pytest.importorskip("duckdb")

# A point well inside Montgomery County, MD (a predicted city).
X, Y = tile_of(39.0915413, -77.1354471)
SOUTH, NORTH, WEST, EAST = tile_bounds(X, Y)
LAT, LON = round((SOUTH + NORTH) / 2, 7), round((WEST + EAST) / 2, 7)
PUBLISHED = datetime(2026, 12, 15, tzinfo=timezone.utc)
CELL_LAT, CELL_LON = dedup_cell_degrees("USMGC")


def at(dlat: float = 0.0, dlon: float = 0.0, *, lat: float = LAT, lon: float = LON) -> tuple[float, float]:
    """A point offset from the anchor in whole dedup cells, centred in its cell."""
    base_lat = (math.floor(lat / CELL_LAT) + 0.5 + dlat) * CELL_LAT
    base_lon = (math.floor(lon / CELL_LON) + 0.5 + dlon) * CELL_LON
    return round(base_lat, 7), round(base_lon, 7)


def source_row(tree_id: str, point: tuple[float, float], **extra) -> dict:
    lat, lon = point
    return {
        "tree_id": tree_id,
        "city": "USMGC",
        "species": extra.pop("species", "Acer rubrum"),
        "latitude": Decimal(f"{lat:.7f}"),
        "longitude": Decimal(f"{lon:.7f}"),
        "cluster_id": tree_id,
        "merged_sources": "OSM_USMGC",
        "reported_missing": False,
        "data_source": "OSM_USMGC",
        "published_data_updated_through": PUBLISHED,
        **extra,
    }


def staged(tree_id: str, point: tuple[float, float], **extra) -> dict:
    lat, lon = point
    return {"tree_id": tree_id, "latitude": lat, "longitude": lon, "crown_width_m": 4.0, **extra}


def write_sources(path: Path, rows: list[dict]) -> str:
    # A city's source file carries only its own columns: its inventory's
    # recorded height, but no LIDAR crown and no borough.
    schema = pa.schema([f for f in TILE_SCHEMA if f.name not in ("height_crown_radius_m", "borough")])
    table = pa.table({f.name: pa.array([r.get(f.name) for r in rows], type=f.type) for f in schema}, schema=schema)
    pq.write_table(table, path)
    return str(path)


def canopy_cell(point: tuple[float, float]) -> int:
    lat, lon = point
    return math.floor(lon / CANOPY_CELL_LON_DEG) * CANOPY_LON_STRIDE + math.floor(lat / CANOPY_CELL_LAT_DEG)


def write_canopy(path: Path, cells: dict[int, tuple[float, float]]) -> str:
    pq.write_table(
        pa.table({
            "city": ["USWAS"] * len(cells),
            "canopy_cell": pa.array(list(cells), pa.int64()),
            "canopy_crown_id": [f"C-{i}" for i in range(len(cells))],
            "canopy_height_m": [h for h, _ in cells.values()],
            "canopy_crown_radius_m": [r for _, r in cells.values()],
            "canopy_source": ["TEST_LIDAR"] * len(cells),
        }),
        path,
    )
    return str(path)


@pytest.fixture(scope="module")
def tile(tmp_path_factory):
    work = tmp_path_factory.mktemp("tile")
    inventory_tree = at()
    lone = at(dlat=40)
    pair = at(dlat=80), at(dlat=80, dlon=1)
    measured = at(dlat=120)
    # Either side of the tile's northern edge, which runs through Rockville:
    # inside the margin and outside the tile, and just inside it.
    past_edge = round(NORTH + CELL_LAT * 0.2, 7), LON
    inside_edge = round(NORTH - CELL_LAT * 0.1, 7), LON
    sources = write_sources(work / "src.parquet", [
        source_row("m-1", inventory_tree),
        source_row("m-edge", past_edge),
        source_row("m-measured", measured, height_m=7.5),
    ])
    tally = Tally.new()
    records = [
        staged("pred-absorbed", (inventory_tree[0] + CELL_LAT * 0.2, inventory_tree[1]),
               species="Quercus rubra", species_confidence=0.95),
        staged("pred-lone", lone, species="Quercus rubra", species_confidence=0.95),
        staged("pred-pair-a", pair[0]),
        staged("pred-pair-b", pair[1]),
        staged("pred-at-edge", inside_edge),
        staged("pred-nowhere", (39.6, -77.9)),  # outside the tile: skipped
    ]
    rows = prediction_rows(records, ["USMGC"], (SOUTH, NORTH, WEST, EAST), PUBLISHED, tally, set())
    canopy = write_canopy(work / "canopy.parquet", {
        canopy_cell(lone): (18.5, 4.0),
        canopy_cell(inventory_tree): (11.0, 3.0),
        canopy_cell(measured): (20.0, 5.0),
    })
    con = duckdb.connect()
    table, counts = settle(con, X, Y, [sources], prediction_table(rows), [canopy])
    return {r["tree_id"]: r for r in table.to_pylist()}, counts, tally


def test_tiles_nest_the_map_blocks():
    # A z11 tile is four z12 blocks: a point's block is inside its tile.
    assert ZOOM == 11
    bx, by = tile_of(LAT, LON, zoom=12)
    assert (bx // 2, by // 2) == (X, Y)
    assert inside(LAT, LON, X, Y)
    assert parse_tile(tile_name(X, Y)) == (X, Y)


def test_a_box_touches_the_tiles_around_it():
    assert tiles_of_boxes([(LAT, LAT, LON, LON)]) == {(X, Y)}
    assert len(tiles_of_boxes([(SOUTH + 0.001, NORTH - 0.001, WEST + 0.001, EAST - 0.001)], margin=MARGIN)) == 9


def test_a_prediction_beside_a_source_tree_is_absorbed(tile):
    rows, counts, _ = tile
    assert "pred-absorbed" not in rows
    assert rows["m-1"]["species"] == "Acer rubrum"
    assert rows["m-1"]["merged_sources"] == "OSM_USMGC"


def test_a_lone_prediction_is_its_own_cluster(tile):
    rows, _, _ = tile
    lone = rows["pred-lone"]
    assert lone["city"] == "USMGC"
    assert lone["data_source"] == lone["merged_sources"] == "PREDICTED_USMGC"
    assert lone["cluster_id"] == "pred-lone"
    assert lone["species"] == "Quercus rubra"
    assert lone["diameter_at_breast_height"] is None
    assert lone["published_data_updated_through"] == PUBLISHED


def test_two_predictions_side_by_side_stay_two_trees(tile):
    rows, _, _ = tile
    assert {"pred-pair-a", "pred-pair-b"} <= set(rows)


def test_a_source_tree_past_the_edge_absorbs_but_is_not_published(tile):
    rows, _, _ = tile
    assert "m-edge" not in rows
    assert "pred-at-edge" not in rows


def test_a_prediction_outside_the_tile_is_skipped(tile):
    rows, _, tally = tile
    assert "pred-nowhere" not in rows
    assert tally.skipped.get("outside the tile") == 1


def test_every_row_takes_the_crown_over_its_position(tile):
    rows, counts, _ = tile
    assert rows["pred-lone"]["height_m"] == 18.5
    assert rows["pred-lone"]["height_crown_radius_m"] == 4.0
    assert rows["m-1"]["height_m"] == 11.0
    assert rows["pred-pair-a"]["height_m"] is None
    assert counts["with LIDAR height"] == 2


def test_a_recorded_height_is_kept_under_a_crown(tile):
    # The inventory's height is the tree's; the survey only fills a gap.
    rows, _, _ = tile
    assert rows["m-measured"]["height_m"] == 7.5
    assert rows["m-measured"]["height_crown_radius_m"] is None


def test_the_tile_has_one_schema(tile):
    rows, counts, _ = tile
    assert counts == {
        "sources": 2, "predictions": 3, "absorbed": 2, "OSM trees in another city": 0, "with height": 3, "with LIDAR height": 2,
    }


def test_an_osm_tree_in_a_new_towns_ground_leaves_the_old_city(tmp_path):
    # Seoul's rectangle holds part of Uijeongbu, a polygon. An extract of
    # Seoul's cut before Uijeongbu was added still lists its trees.
    in_uijeongbu, in_seoul = (37.7, 127.05), (37.65, 127.05)
    x, y = tile_of(*in_uijeongbu)
    assert tile_of(*in_seoul) == (x, y)

    def row(tree_id: str, city: str, point: tuple[float, float], source: str = "OSM", **extra) -> dict:
        label = f"{source}_{city}"
        return source_row(tree_id, point, city=city, data_source=label, merged_sources=label, **extra)

    seoul = write_sources(tmp_path / "krsel.parquet", [
        row("osm-shared", "KRSEL", in_uijeongbu),
        row("osm-only-in-the-old-extract", "KRSEL", in_uijeongbu),
        row("osm-seoul", "KRSEL", in_seoul),
        # Corrected across the line, but surveyed in Seoul: still Seoul's.
        row("osm-nudged", "KRSEL", in_uijeongbu,
            source_latitude=Decimal("37.65"), source_longitude=Decimal("127.05")),
        # An inventory is clipped by its own ingest, not here.
        row("inventory", "KRSEL", in_uijeongbu, source="COMMUNITY"),
    ])
    uijeongbu = write_sources(tmp_path / "krujb.parquet", [row("osm-shared", "KRUJB", in_uijeongbu)])
    table, counts = settle(duckdb.connect(), x, y, [seoul, uijeongbu], prediction_table([]), [])
    assert sorted((r["tree_id"], r["city"]) for r in table.to_pylist()) == [
        ("inventory", "KRSEL"), ("osm-nudged", "KRSEL"), ("osm-seoul", "KRSEL"), ("osm-shared", "KRUJB"),
    ]
    assert counts["OSM trees in another city"] == 2


def test_a_prediction_in_no_predicting_city_belongs_to_none():
    # Montgomery is predicted; the same point offered only to a city that
    # publishes no predictions is no city's.
    tally = Tally.new()
    rows = prediction_rows([staged("pred-x", (LAT, LON))], ["USNYC"], (SOUTH, NORTH, WEST, EAST),
                           PUBLISHED, tally, set())
    assert rows == []
    assert tally.skipped == {"in no city that publishes predictions": 1}


def test_inputs_round_trip():
    inputs = TileInputs.parse("z11_585_783|USMGC,USPGC|USWAS")
    assert inputs.sources == ("USMGC", "USPGC") and inputs.canopy == ("USWAS",)
    assert TileInputs.parse(inputs.argument()) == inputs
    assert TileInputs.parse("z11_1_2||").sources == ()


@pytest.mark.parametrize(
    "record, name",
    [
        ({"species": "quercus rubra", "species_confidence": 0.9}, "Quercus rubra"),
        ({"species": "Quercus rubra", "species_confidence": 0.5, "genus": "Quercus", "genus_confidence": 0.85},
         "Quercus"),
        ({"species": "Quercus rubra", "species_confidence": 0.5, "leaf_habit": "conifer"}, "Unknown conifer"),
        ({"species": "Quercus rubra", "species_confidence": 0.5}, None),
        ({}, None),
    ],
)
def test_a_prediction_is_named_only_when_the_model_is_sure(record, name):
    assert prediction_name(record) == name

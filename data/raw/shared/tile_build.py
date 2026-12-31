"""Settling one world tile's trees (docs/WORLD_TILES.md).

`tile_trees.py` is the python datasource every tile model reads; the work is
here so tests can run it over fixture files. A tile's rows are

* the source rows inside it: every city's own merged sources, from the
  `{code}_tree_source_v2.parquet` each `source-{code}` job publishes, passed
  through unchanged (two cities' inventories are never merged here);
* its staged predictions, given the city whose territory holds them and
  dropped where a source tree shares a dedup cell with them;
* for every one of them, the LIDAR crown over its published position;
* and the trees Wikipedia lists by name: the name and why it matters on the
  source tree each one is, or a row of its own where there is none.

A tile's staged predictions, `z11_{x}_{y}_predicted_staging.parquet` in the
jobs bucket (imagery_model bulk_predict upload), one row per detection, one
row group per z13 map tile (bulk_predict.write_tiles):

    tree_id          string   `pred-{model}{imagery}-{cell}`: the run, the imagery
                              year and the detection's own z28 cell, so the
                              same model on the same imagery mints the same id
                              (bulk_predict.prediction_id)
    city             string   the city whose run predicted it; not who
                              publishes it, which the tile decides by territory
    latitude         double   crown centre
    longitude        double
    genus            string   the model's genus label, or null
    species          string   the model's species label, or null
    score            double   detection confidence
    crown_width_m    double   the model's crown-head width, or null
    run_id           string   the training run that predicted it
    imagery_version  string
    species_confidence double the model's probability for `species`, or null
    genus_confidence double   the model's probability for `genus`, or null
    leaf_habit       string   deciduous | conifer | evergreen when every top
                              species candidate shares it, else null (optional)
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any, Iterable, Mapping, Sequence

import pyarrow as pa
import requests

from shared import individual_trees
from shared.city_derived import DATA_VERSION, TREES_BASE_URL
from shared.ingest import (
    SNAP_CELL_LAT_DEG,
    SNAP_CELL_LON_DEG,
    SNAP_CELL_LON_MULTIPLIER,
    STAGING_BASE_URL,
    UpstreamUnavailable,
    LEAF_HABIT_SENTINELS,
    PREDICTED_DATA_SOURCES,
    dedup_cell_degrees,
    in_city_territory,
    normalize_species,
    report_species_cleanup,
    staging_modified_at,
    staging_url,
)
from shared.notable import UNKNOWN_SPECIES, link_worldwide
from shared.registers import object_name, staged_features
from shared.world_tiles import MARGIN, parse_tile, tile_bounds

# --- The tile's columns ------------------------------------------------------
#
# Every column any city publishes, so every tile has one schema and a city's
# file is a projection of it. A source row carries what its city's target
# writes; the extra columns of other cities are null. `border_duplicate` is
# the two cities' `{code}_border_duplicate` under one name (always false once
# published), and `published_data_updated_through` each city's own watermark.

DECIMAL_LATITUDE = pa.decimal128(9, 7)
DECIMAL_LONGITUDE = pa.decimal128(10, 7)
WATERMARK = pa.timestamp("us", tz="UTC")

BASE_COLUMNS: dict[str, pa.DataType] = {
    "tree_id": pa.string(),
    "city": pa.string(),
    "species": pa.string(),
    "tree_name": pa.string(),
    "plant_date": pa.date32(),
    "diameter_at_breast_height": pa.float64(),
    "latitude": DECIMAL_LATITUDE,
    "longitude": DECIMAL_LONGITUDE,
    "submission_photo_url": pa.string(),
    "cultivar": pa.string(),
    "crown_width_m": pa.float64(),
    "significance": pa.string(),
    "significance_source": pa.string(),
    "cluster_id": pa.string(),
    "merged_sources": pa.string(),
    "merged_tree_ids": pa.string(),
    "reported_missing": pa.bool_(),
    "data_source": pa.string(),
}
# Columns only some cities publish, and the LIDAR height the tile adds where a
# source recorded none (`height_m` is every city's: its inventory's own
# height, or null).
EXTRA_COLUMNS: dict[str, pa.DataType] = {
    "borough": pa.string(),
    "source_latitude": DECIMAL_LATITUDE,
    "source_longitude": DECIMAL_LONGITUDE,
    "position_adjustment": pa.string(),
    "position_shift_m": pa.float64(),
    "border_duplicate": pa.bool_(),
    "height_m": pa.float64(),
    "height_crown_radius_m": pa.float64(),
    "published_data_updated_through": WATERMARK,
}
TILE_COLUMNS: dict[str, pa.DataType] = {**BASE_COLUMNS, **EXTRA_COLUMNS}
TILE_SCHEMA = pa.schema(TILE_COLUMNS)

# --- Predictions -------------------------------------------------------------

ID_PREFIX = "pred-"
# The probability a species or genus label needs before it is published.
# Calibrated on the three-city v13 run's Boston validation: names at 0.8 or
# more were right about 80% of the time, on about 30% of matched trees.
NAME_CONFIDENCE = 0.8


def _confident(record: Mapping[str, Any], label: str) -> str | None:
    """The record's *label* ("species" or "genus") when its confidence clears
    NAME_CONFIDENCE, else None."""
    raw = record.get(label)
    try:
        confidence = float(record.get(f"{label}_confidence"))
    except (TypeError, ValueError):
        return None
    if not raw or not str(raw).strip() or not confidence >= NAME_CONFIDENCE:
        return None
    return str(raw).strip()


def prediction_name(record: Mapping[str, Any]) -> str | None:
    """A confident species, else a confident genus, else the leaf-habit
    sentinel, else None (Unknown)."""
    species = _confident(record, "species")
    if species:
        return normalize_species(species)
    genus = _confident(record, "genus")
    # normalize_species capitalises a bare genus like any other name.
    if genus:
        return normalize_species(genus.split()[0])
    habit = str(record.get("leaf_habit") or "").strip().lower()
    return LEAF_HABIT_SENTINELS.get(habit)


def _positive_float_or_none(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


@dataclass
class Tally:
    """What a tile did with its staged predictions, reported once."""

    skipped: dict[str, int]
    species: dict[str, int]

    @classmethod
    def new(cls) -> "Tally":
        return cls({}, {})

    def skip(self, reason: str, count: int = 1) -> None:
        if count:
            self.skipped[reason] = self.skipped.get(reason, 0) + count

    def report(self, tile: str) -> None:
        for reason, count in sorted(self.skipped.items()):
            print(f"Tile {tile}: skipped {count:,} predictions ({reason})", file=sys.stderr)
        report_species_cleanup(self.species, city="Predicted")


def claimant(latitude: float, longitude: float, cities: Sequence[str]) -> str | None:
    """The first of *cities* whose territory holds the point; territories do
    not overlap, so the order only saves time."""
    for code in cities:
        if in_city_territory(code, latitude, longitude):
            return code
    return None


def prediction_rows(
    records: Iterable[Mapping[str, Any]],
    cities: Sequence[str],
    bounds: tuple[float, float, float, float],
    published: datetime,
    tally: Tally,
    seen: set[str],
) -> list[dict[str, Any]]:
    """The canonical rows of staged predictions inside *bounds*, each given
    the first of *cities* (those that publish predictions) whose territory
    holds it. A row in none of them belongs to no city and is dropped."""
    south, north, west, east = bounds
    cities = [c for c in cities if c in PREDICTED_DATA_SOURCES]
    rows: list[dict[str, Any]] = []
    for record in records:
        tree_id = str(record.get("tree_id") or "").strip()
        if not tree_id.startswith(ID_PREFIX):
            tally.skip(f"id without the {ID_PREFIX!r} prefix")
            continue
        if tree_id in seen:
            tally.skip("repeated id")
            continue
        try:
            latitude = round(float(record["latitude"]), 7)
            longitude = round(float(record["longitude"]), 7)
        except (KeyError, TypeError, ValueError):
            tally.skip("invalid coordinates")
            continue
        if not (south <= latitude < north and west <= longitude < east):
            tally.skip("outside the tile")
            continue
        city = claimant(latitude, longitude, cities)
        if city is None:
            tally.skip("in no city that publishes predictions")
            continue
        seen.add(tree_id)
        species = prediction_name(record)
        tally.species[species or "Unknown"] = tally.species.get(species or "Unknown", 0) + 1
        source = PREDICTED_DATA_SOURCES[city]
        rows.append(
            {
                "tree_id": tree_id,
                "city": city,
                "species": species or "Unknown",
                "latitude": latitude,
                "longitude": longitude,
                "crown_width_m": _positive_float_or_none(record.get("crown_width_m")),
                "cluster_id": tree_id,
                "merged_sources": source,
                "reported_missing": False,
                "data_source": source,
                "published_data_updated_through": published,
            }
        )
    return rows


def prediction_table(rows: list[dict[str, Any]]) -> pa.Table:
    """*rows* (prediction_rows, add_notables) as a table of the tile's schema."""
    columns = {}
    for name, kind in TILE_COLUMNS.items():
        values = [row.get(name) for row in rows]
        if kind in (DECIMAL_LATITUDE, DECIMAL_LONGITUDE):
            values = [None if v is None else Decimal(f"{v:.7f}") for v in values]
        columns[name] = pa.array(values, type=kind)
    return pa.table(columns, schema=TILE_SCHEMA)


# --- The settle --------------------------------------------------------------

# The canopy tables' grid (shared/canopy.py builds them on the snap grid).
CANOPY_CELL_LAT_DEG = SNAP_CELL_LAT_DEG
CANOPY_CELL_LON_DEG = SNAP_CELL_LON_DEG
CANOPY_LON_STRIDE = SNAP_CELL_LON_MULTIPLIER


def _sql_list(values: Iterable[str]) -> str:
    return "[" + ", ".join("'" + v.replace("'", "''") + "'" for v in values) + "]"


def _grid_cell(lon: str, lat: str, lat_deg: float, lon_deg: float, dx: float, dy: float) -> str:
    """tree_dedup.preql's grid_cell, over DOUBLE columns."""
    return (
        f"cast(floor({lon} / {lon_deg!r} + {dx}) as bigint) * 10000000"
        f" + cast(floor({lat} / {lat_deg!r} + {dy}) as bigint)"
    )


GRIDS = ((0, 0), (0.5, 0), (0, 0.5), (0.5, 0.5))


def load_sources(con, files: Sequence[str], bounds: tuple[float, float, float, float]) -> None:
    """Table `src`: every source row within MARGIN of the tile, in the tile's
    columns. A file missing a column (most cities publish no borough) reads
    it as null."""
    south, north, west, east = bounds
    con.execute(
        "CREATE OR REPLACE TABLE src (" + ", ".join(f"{n} {_duck_type(k)}" for n, k in TILE_COLUMNS.items()) + ")"
    )
    if not files:
        return
    con.execute(f"CREATE OR REPLACE VIEW src_raw AS SELECT * FROM read_parquet({_sql_list(files)}, union_by_name = true)")
    have = {row[0] for row in con.execute("DESCRIBE src_raw").fetchall()}
    select = ", ".join(
        f"cast({name if name in have else 'NULL'} as {_duck_type(kind)})" for name, kind in TILE_COLUMNS.items()
    )
    con.execute(
        f"INSERT INTO src SELECT {select} FROM src_raw"
        f" WHERE latitude >= {south - MARGIN!r} AND latitude < {north + MARGIN!r}"
        f" AND longitude >= {west - MARGIN!r} AND longitude < {east + MARGIN!r}"
    )


def _duck_type(kind: pa.DataType) -> str:
    if kind == DECIMAL_LATITUDE:
        return "DECIMAL(9,7)"
    if kind == DECIMAL_LONGITUDE:
        return "DECIMAL(10,7)"
    if kind == WATERMARK:
        return "TIMESTAMPTZ"
    return {
        pa.string(): "VARCHAR",
        pa.float64(): "DOUBLE",
        pa.bool_(): "BOOLEAN",
        pa.date32(): "DATE",
    }[kind]


def absorb(con, cities: Iterable[str]) -> int:
    """Drop from table `pred` every prediction that shares one of the four
    staggered dedup cells of its city with a source row (tree_dedup.preql: a
    prediction is absorbed by any other tree). Returns how many went."""
    before = con.execute("SELECT count(*) FROM pred").fetchone()[0]
    for city in sorted(set(cities)):
        lat_deg, lon_deg = dedup_cell_degrees(city)
        for dx, dy in GRIDS:
            p_cell = _grid_cell("cast(p.longitude as double)", "cast(p.latitude as double)", lat_deg, lon_deg, dx, dy)
            s_cell = _grid_cell("cast(s.longitude as double)", "cast(s.latitude as double)", lat_deg, lon_deg, dx, dy)
            con.execute(
                f"DELETE FROM pred WHERE city = '{city}' AND tree_id IN ("
                f"SELECT p.tree_id FROM pred p JOIN (SELECT DISTINCT {s_cell} AS cell FROM src s) c"
                f" ON {p_cell} = c.cell WHERE p.city = '{city}')"
            )
    return before - con.execute("SELECT count(*) FROM pred").fetchone()[0]


def attach_heights(con, canopy_files: Sequence[str], bounds: tuple[float, float, float, float]) -> None:
    """Fill `height_m` and `height_crown_radius_m` of table `tile` from the
    canopy tables' cell under each row's published position (the snap grid
    shared/canopy.py builds them on), on the rows whose source recorded no
    height: an inventory's own height is the tree's, and the survey only
    supplements it. Where two tables hold a cell, the taller crown wins."""
    if not canopy_files:
        return
    south, north, west, east = bounds
    lo = int(west // CANOPY_CELL_LON_DEG) * CANOPY_LON_STRIDE
    hi = (int(east // CANOPY_CELL_LON_DEG) + 1) * CANOPY_LON_STRIDE
    cell = (
        f"cast(floor(cast(longitude as double) / {CANOPY_CELL_LON_DEG!r}) as bigint) * {CANOPY_LON_STRIDE}"
        f" + cast(floor(cast(latitude as double) / {CANOPY_CELL_LAT_DEG!r}) as bigint)"
    )
    con.execute(
        f"CREATE OR REPLACE TABLE canopy AS SELECT canopy_cell, max(canopy_height_m) AS h,"
        f" arg_max(canopy_crown_radius_m, canopy_height_m) AS r"
        f" FROM read_parquet({_sql_list(canopy_files)}, union_by_name = true)"
        f" WHERE canopy_cell >= {lo} AND canopy_cell < {hi} GROUP BY canopy_cell"
    )
    con.execute(
        f"UPDATE tile SET height_m = c.h, height_crown_radius_m = c.r FROM canopy c"
        f" WHERE tile.height_m IS NULL AND tile.latitude IS NOT NULL AND tile.longitude IS NOT NULL AND c.canopy_cell = {cell.replace('longitude', 'tile.longitude').replace('latitude', 'tile.latitude')}"
    )


# --- Notable trees -----------------------------------------------------------


def _register_box(x: int, y: int) -> tuple[float, float, float, float]:
    """The tile and its margin, as shared.registers takes a box. Two tiles see
    the same listed tree and the same source trees around it, so they agree on
    which one it is even when that stands across the edge."""
    south, north, west, east = tile_bounds(x, y)
    return south - MARGIN, north + MARGIN, west - MARGIN, east + MARGIN


def _register_published() -> datetime | None:
    published = staging_modified_at(object_name(individual_trees.REGISTER))
    return published if published.timestamp() > 0 else None


def staged_notables(x: int, y: int) -> list[dict[str, Any]]:
    """The listed trees in and around the tile; none before the register's
    first run. A failed read raises: a tile built without them would publish
    its trees with their names gone."""
    published = _register_published()
    if published is None:
        return []
    rows = []
    for tree in staged_features(individual_trees.REGISTER, individual_trees.LAYER, _register_box(x, y)):
        rows.append({**individual_trees.placed(tree), "published": published})
    return rows


def notables_published_at(x: int, y: int) -> datetime | None:
    """When the register was staged, for a tile with a listed tree in or around
    it; None for every other, so a new copy rebuilds a few tiles and not all.
    An edit's own date would not do: the tile's sources have usually been
    published since."""
    return _register_published() if staged_notables(x, y) else None


def add_notables(con, notables: Sequence[Mapping[str, Any]], cities: Sequence[str]) -> None:
    """Put the listed trees into table `src`, before anything reads it: each
    one's name and description on the source tree it is
    (shared.notable.link_worldwide), and one that is none of them as a tree of
    its own, of the city whose ground it stands on. It then counts as any
    source tree does: a prediction in its cell is absorbed.

    A city's own register or an approved report comes first: a value already
    there is kept, and a blurb keeps its source; a species is given only to a
    tree without one. Predictions are never named, their ids change with a run."""
    if not notables:
        return
    # Past the farthest runner-up a link is measured against (90 m).
    reach, reach_lon = 0.001, 0.002
    near = " OR ".join(
        f"(latitude BETWEEN {n['latitude'] - reach!r} AND {n['latitude'] + reach!r}"
        f" AND longitude BETWEEN {n['longitude'] - reach_lon!r} AND {n['longitude'] + reach_lon!r})"
        for n in notables
    )
    names = ("tree_id", "species", "latitude", "longitude")
    found = con.execute(
        f"SELECT tree_id, species, cast(latitude as double), cast(longitude as double) FROM src WHERE {near}"
    ).fetchall()
    linked = link_worldwide(list(notables), [dict(zip(names, row)) for row in found])
    for tree_id, notable in linked.items():
        con.execute(
            "UPDATE src SET tree_name = coalesce(tree_name, $name),"
            " significance = coalesce(significance, $text),"
            " significance_source = CASE WHEN significance IS NULL AND $text IS NOT NULL THEN $source"
            " ELSE significance_source END,"
            f" species = CASE WHEN species IS NULL OR list_contains({_sql_list(sorted(UNKNOWN_SPECIES))}, species)"
            " THEN coalesce($species, species) ELSE species END WHERE tree_id = $id",
            {"id": tree_id, "name": notable["name"], "text": notable["description"], "source": notable["article"],
             "species": notable["species"]},
        )
    taken = {notable["tree_id"] for notable in linked.values()}
    rows = []
    for notable in notables:
        city = claimant(notable["latitude"], notable["longitude"], cities)
        if notable["tree_id"] in taken or city is None:
            continue
        rows.append({
            "tree_id": notable["tree_id"],
            "city": city,
            "species": notable["species"] or "Unknown",
            "tree_name": notable["name"],
            "latitude": notable["latitude"],
            "longitude": notable["longitude"],
            "significance": notable["description"],
            "significance_source": notable["article"] if notable["description"] else None,
            "cluster_id": notable["tree_id"],
            "merged_sources": individual_trees.DATA_SOURCE,
            "reported_missing": False,
            "data_source": individual_trees.DATA_SOURCE,
            "published_data_updated_through": notable["published"],
        })
    con.register("listed_in", prediction_table(rows))
    con.execute("INSERT INTO src SELECT * FROM listed_in")
    con.unregister("listed_in")


def settle(
    con,
    x: int,
    y: int,
    source_files: Sequence[str],
    predictions: pa.Table,
    canopy_files: Sequence[str],
    notables: Sequence[Mapping[str, Any]] = (),
    cities: Sequence[str] = (),
) -> tuple[pa.Table, dict[str, int]]:
    """The tile's rows, and counts of what went where. *cities* are those a
    listed tree no source holds can belong to."""
    bounds = tile_bounds(x, y)
    south, north, west, east = bounds
    load_sources(con, source_files, bounds)
    add_notables(con, notables, cities)
    con.register("pred_in", predictions)
    con.execute("CREATE OR REPLACE TABLE pred AS SELECT * FROM pred_in")
    con.unregister("pred_in")
    cities = [r[0] for r in con.execute("SELECT DISTINCT city FROM pred").fetchall()]
    absorbed = absorb(con, cities)
    inside = (
        f"latitude >= {south!r} and latitude < {north!r} and longitude >= {west!r} and longitude < {east!r}"
    )
    columns = ", ".join(TILE_COLUMNS)
    con.execute(
        f"CREATE OR REPLACE TABLE tile AS SELECT {columns} FROM src WHERE {inside}"
        f" UNION ALL SELECT {columns} FROM pred"
    )
    # A source row arrives with its inventory's recorded height or none; one
    # without takes the crown over the tree as published, like a prediction.
    con.execute("UPDATE tile SET height_crown_radius_m = NULL")
    attach_heights(con, canopy_files, bounds)
    table = con.execute(f"SELECT {columns} FROM tile ORDER BY tree_id").fetch_arrow_table()
    counts = {
        "sources": con.execute(f"SELECT count(*) FROM src WHERE {inside}").fetchone()[0],
        "predictions": con.execute("SELECT count(*) FROM pred").fetchone()[0],
        "absorbed": absorbed,
        "with height": con.execute("SELECT count(*) FROM tile WHERE height_m IS NOT NULL").fetchone()[0],
        "with LIDAR height": con.execute(
            "SELECT count(*) FROM tile WHERE height_crown_radius_m IS NOT NULL"
        ).fetchone()[0],
        "listed": con.execute(
            f"SELECT count(*) FROM tile WHERE data_source = '{individual_trees.DATA_SOURCE}'"
        ).fetchone()[0],
    }
    return table.cast(TILE_SCHEMA), counts


def now() -> datetime:
    return datetime.now(timezone.utc)


# --- Inputs ------------------------------------------------------------------
#
# A tile model names its inputs in one argument, so the script and the
# datasources that order the jobs are written from the same list
# (tools/sync_tiles.py): `z11_{x}_{y}|SOURCE,CITIES|CANOPY,TABLES`, the codes
# of the cities whose source files it reads and of the cities whose canopy
# tables it reads (each table under its owner's code, shared/canopy.py).


@dataclass(frozen=True)
class TileInputs:
    name: str
    sources: tuple[str, ...]
    canopy: tuple[str, ...]

    @classmethod
    def parse(cls, argument: str) -> "TileInputs":
        name, sources, canopy = (argument.split("|") + ["", ""])[:3]
        split = lambda text: tuple(c for c in text.split(",") if c)  # noqa: E731
        return cls(name, split(sources), split(canopy))

    def argument(self) -> str:
        return f"{self.name}|{','.join(self.sources)}|{','.join(self.canopy)}"


def source_url(code: str) -> str:
    return f"{TREES_BASE_URL}/{code.lower()}_tree_source_v{DATA_VERSION}.parquet"


def tile_url(name: str) -> str:
    return f"{TREES_BASE_URL}/tiles/{name}_v{DATA_VERSION}.parquet"


def staged_tile_name(name: str) -> str:
    """The tile's staged predictions; the suffix puts it in the jobs' bucket
    (shared.ingest.staging_url)."""
    return f"{name}_predicted_staging.parquet"


def canopy_url(code: str) -> str:
    return f"{STAGING_BASE_URL}/{code.lower()}_canopy_height.parquet"


def last_modified(url: str) -> datetime | None:
    """The object's publication time; None when there is no object."""
    response = requests.head(f"{url}?cb={int(time.time())}", timeout=60, allow_redirects=True)
    if response.status_code == 404:
        return None
    if response.status_code >= 400:
        raise UpstreamUnavailable(f"HEAD {url} returned HTTP {response.status_code}")
    return parsedate_to_datetime(response.headers["Last-Modified"]).astimezone(timezone.utc)


def input_urls(inputs: TileInputs) -> dict[str, str]:
    return {
        **{f"{code} source": source_url(code) for code in inputs.sources},
        "staged predictions": staging_url(staged_tile_name(inputs.name)),
        **{f"{code} canopy": canopy_url(code) for code in inputs.canopy},
    }


def newest_input(inputs: TileInputs) -> datetime:
    """The tile's watermark: the newest of its inputs that exist."""
    stamps = [*(last_modified(u) for u in input_urls(inputs).values()), notables_published_at(*parse_tile(inputs.name))]
    times = [t for t in stamps if t is not None]
    return max(times, default=datetime(1970, 1, 1, tzinfo=timezone.utc))


def newest_tile(tiles: Iterable[str]) -> datetime:
    """A city's watermark: the newest of its tiles."""
    times = [t for t in (last_modified(tile_url(n)) for n in tiles) if t is not None]
    return max(times, default=datetime(1970, 1, 1, tzinfo=timezone.utc))

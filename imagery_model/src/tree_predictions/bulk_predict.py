"""Predict a city's NAIP tiles with one run and stage the result in the world
tiles, which give each row to the city whose territory holds it as
``PREDICTED_{code}`` (data/raw/shared/tile_build.py, docs/WORLD_TILES.md).

Three steps, each a subcommand, each writing its own output so a run that
dies loses at most the last few minutes:

``plan``
    Which tiles.  Every published tree of the city (any source but an earlier
    prediction) marks the grid tile it falls in, the marks are dilated by one
    tile in every direction (``--rings``), and tiles whose centre is outside
    the city's territory are dropped.  That covers the streets, yards and
    parks around the inventory and skips open water and the airport.
    ``--boundary FILE`` (GeoJSON) also drops tiles whose centre is outside
    its polygons, and with ``--fill`` every tile inside is planned, published
    trees or not -- for suburbs with no inventory, whose few OSM points miss
    most streets (``bulk_areas/usbos-metro-circle.geojson``).  The plan keeps
    the polygon, and the reviewer map draws it.  A tile is kept when its
    centre is on the ground of any city that publishes predictions
    (``PREDICTED_DATA_SOURCES``): a run covers ground, not a city, and
    Boston's covers the towns carved out of its metro.  ``--skip-plan PLAN``
    (repeatable) leaves out an earlier plan's tiles, so a fill plan over new
    ground predicts only the gaps; ``upload`` patches it in.  The grid is full-tile steps on point_predict's half-tile lattice in
    the imagery's UTM zone, so each planned tile is exactly the tile
    ``point_predict`` (and the reviewer's "Predict at") would cut there.

``predict``
    Runs planned tiles through ``point_predict.predict_tile`` -- the
    reviewer's own fetch, decode and bundle path -- inside a time budget, and
    writes the tile records under ``<out>/tiles`` as parquet parts of about a
    thousand tiles (``tile_store``).  Tiles are
    predicted in context: from chip-sized windows that each discard a margin
    at every edge, so no detection comes from near a window's edge.  A tile
    predicted alone piles low-score detections on its border (Boston's v13
    pass: 5x the interior density in the outer 0.6 m).  The plan fixes the
    margin (``plan --margin``, 64 px): the windows' cores then tile a block
    of 3 x 3 tiles, sixteen windows for nine tiles, and ``predict`` works a
    block at a time.  The effect at a window's edge is gone by 32 px
    (``point_predict.DEFAULT_MARGIN_PX`` has the measurement).  A plan
    written before the margin was recorded keeps the quarter-tile margin it
    was started with, four windows of its own for every tile, and
    ``--no-context`` predicts tiles alone, as the reviewer's "Predict at"
    does.  Run it again to continue; a tile already written is skipped.
    Only the cells a window keeps go through the model's full-resolution
    layers (``model.forward_region``; the values are those of a whole pass).
    ``--shard K/N`` splits the plan into N disjoint sets, one process each.
    ``--device dml`` runs the network on an AMD or Intel GPU on Windows
    through ONNX Runtime's DirectML provider (``uv sync --group directml``;
    ``point_predict.OnnxNetwork``): the same values as the CPU to 1e-5, ~50x
    faster on an RX 6800 XT, so imagery reads become the bottleneck.
    NAIP windows are cached under
    ``artifacts/point-tiles/coverage-v3`` and a cached tile is found from the plan's UTM
    zone, so predicting again with a later run neither reads imagery nor
    searches the STAC catalog (it uses the newest year cached).

    After the coverage fix, use ``--refresh-imagery --year 2023`` to rerun
    legacy records, including status=ok. This is opt-in and resumes across
    batches: records stamped with the new imagery version are skipped.
    Without ``--tile-list`` this refreshes ALL legacy records, not just known
    blank strips. For a scoped repair, ``--tile-list selection.json`` accepts
    a JSON array of plan record stems, e.g. ["2084_30525", "2074_30515"]. Include
    neighbouring prediction tiles when their context windows used damaged
    imagery. Old image caches remain intact; a rebuilt tile's new record is
    read instead of its old one.
    Neither option assembles, uploads, or publishes anything. Deploy this code
    to the prediction host first: run-bundle transfers model files, not code.

``assemble``
    Keeps the detections at or above ``--threshold``, drops the second of two
    detections from *different* tiles within ``--seam-radius-m`` (a crown on
    a tile seam is seen from both sides; the merge never joins two
    predictions, so this is the only place that can), mints each row's ``pred-``
    id from its model, imagery and position (``prediction_id``) and writes ``<out>/{code}_predicted_staging.parquet`` in the contract
    the tiles read, and ``<out>/coverage.json``, the plan tiles it predicted:
    the ground ``upload`` replaces.  ``--from-bundles DIR`` assembles reviewer tile
    bundles instead, for a pilot over tiles already exported.

    Each row also gets a ``leaf_habit`` (deciduous, conifer, evergreen or
    null): the habit every one of the detection's top species candidates
    shares, looked up in the published enrichment table (``--habits``).  The
    ingest publishes it as ``Unknown deciduous`` / ``Unknown conifer`` /
    ``Unknown evergreen`` where the name itself is too unsure to publish, so
    the map can still draw the tree's form and season.  Tiles predicted
    before the top-5 candidates were recorded have none and get null.

Masks (``prediction_masks/*.geojson``, ``--masks DIR``)
    Ground the imagery no longer shows -- a construction site cleared since
    the flight, a building that went up -- is masked: every staged file
    ``assemble`` and ``upload`` write drops the rows inside a mask polygon,
    whichever run they came from, and the counts go to ``mask.json``.  So a
    rerun or a new model never brings them back.  ``mask --staged URL --city
    CODE --out DIR`` applies the masks to one file as it is, for a mask added
    after a tile was published.

``remint``
    Rewrites a staged file (``--staged``) with
    every id minted from its row in the current format, nothing else changed
    but the masks applied; ``upload`` then stages it.  For moving a city off
    the old hashed ids without predicting again.

``retile``
    Rewrites a staged file (``--staged``) with one
    row group per map tile (``TILE_ZOOM``), the same rows and ids.  Every step
    here writes that layout; this is for a file that was staged before it, or
    put together by hand.  ``upload`` then stages it.

``overview``
    Writes ``<out>/overview.json`` for the reviewer's map: every planned
    tile's footprint and state, every detection (score, genus, and whether a
    published tree would absorb it in the merge), and the city's published
    trees.  Cheap; rerun it after each ``predict`` batch.

``compact``
    Rewrites the one-JSON-per-tile records of a run started before parquet
    parts, ~30x smaller; ``--delete`` then removes the JSON.  Every step reads
    either, so this only saves disk.  Not while ``predict`` runs on it.
    Positions round to 1 cm, so assembling again after it gives about one
    detection in twenty a new id: leave a published run alone unless its
    tiles are to be uploaded again.

``sync`` and ``run-bundle``
    Carry a run between machines through a private bucket (default
    ``gs://arborary-world-curation-archive/bulk``).  ``sync`` pulls then
    pushes ``plan.json`` and ``tiles/`` (never deleting, never replacing a
    newer file), so either machine continues where the other stopped -- but
    run ``predict`` on one machine at a time.  ``predict --sync`` pulls
    before its batch and pushes after it.  ``run-bundle push|pull`` copies
    the files ``predict`` loads -- the checkpoint the evaluation names, the
    run and cohort metadata, the chip normalization -- about 350 MB.

``upload``
    Stages the run into the world tiles it touches, in the jobs' us-east1
    bucket: each tile keeps its published rows except on the ground this run
    covered (``coverage.json``), where the run's rows replace them and a
    detection either side of the edge within the seam radius of one from the
    other side loses to the higher score (``patch_onto``).  That is what makes
    the tiles' next refresh publish the rows -- and retires the prediction ids
    it replaces.  So it first asks the local
    reviewer to freeze the predictions people have checked in on or reported
    (``POST /api/satellite/freeze-confirmed``, reviewer/frozenPredictions.ts),
    and refuses to upload when the reviewer cannot be reached.  Start it with
    ``cd reviewer && pnpm start``.

Example (Boston, v13: every tile in the metro circle)::

    uv run --group imagery --group train python -m tree_predictions.bulk_predict plan \\
      --city USBOS --run sf-boston-nyc-naip-swin-30cm-v13-curated-finetune --out artifacts/bulk/usbos-v13 \\
      --fill --boundary bulk_areas/usbos-metro-circle.geojson
    uv run --group imagery --group train python -m tree_predictions.bulk_predict predict \\
      --out artifacts/bulk/usbos-v13 --max-minutes 15 --near 42.33,-71.08 --sync

Continuing on another machine (gcloud signed in; stop ``predict`` on the first
one), then rerun the ``predict`` line above until nothing is left::

    uv run --group imagery python -m tree_predictions.bulk_predict run-bundle pull \\
      --run sf-boston-nyc-naip-swin-30cm-v13-curated-finetune
    uv run --group imagery python -m tree_predictions.bulk_predict sync pull --out artifacts/bulk/usbos-v13
    uv run --group imagery python -m tree_predictions.bulk_predict assemble \\
      --out artifacts/bulk/usbos-v13 --threshold 0.15

Nothing here knows about splits: these rows are published as unreviewed
predictions, and keeping them out of training labels is the training side's
job (they carry ``data_source = PREDICTED_{code}`` and ``pred-`` ids).
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from tree_predictions import settle, tile_store
from tree_predictions.point_predict import (
    DEFAULT_MARGIN_PX,
    IMAGERY_CACHE_VERSION,
    INGEST_PATH,
    PARQUET_URL,
    block_tiles,
    city_boxes,
    family_boundaries,
    family_ground,
    predicted_cities,
)

from tree_predictions.run_inventory import INVENTORY_NAME, inventory_object_name, write_inventory
from tree_predictions.tile_store import PartWriter, TileStore
from tree_predictions.windows_speed import disable_power_throttling

ID_PREFIX = "pred-"
MODEL_CROWN_METHOD = "model_crown_head"
STAGED_COLUMNS = (
    "tree_id", "city", "latitude", "longitude", "genus", "species", "score",
    "crown_width_m", "run_id", "imagery_version", "species_confidence", "genus_confidence",
    "leaf_habit",
)
ENRICHMENT_URL = "https://storage.googleapis.com/trilogy_public_models/duckdb/trees/tree_enrichment_v2.parquet"
# The jobs' us-east1 bucket; data/raw/shared/ingest.py (staging_url) reads the same place.
# Predictions are staged by world tile (data/raw/shared/tile_build.py,
# docs/WORLD_TILES.md): one file per Web Mercator z11 tile, which the tile's
# job reads and gives to the city whose territory holds each row.
TILE_STAGING_URL = "https://storage.googleapis.com/trilogy_job_data_us_east1/duckdb/staging/{tile}_predicted_staging.parquet"
WORLD_TILE_ZOOM = 11
DECIDUOUS, CONIFER, EVERGREEN = "deciduous", "conifer", "evergreen"


# ---------------------------------------------------------------------------
# Pure pieces
# ---------------------------------------------------------------------------


def boundary_polygons(geometry: dict[str, Any]) -> list[list[list[list[float]]]]:
    """A GeoJSON geometry, Feature or FeatureCollection as a list of polygons
    (each a list of [lon, lat] rings)."""
    if geometry.get("type") == "FeatureCollection":
        return [p for f in geometry["features"] for p in boundary_polygons(f)]
    if geometry.get("type") == "Feature":
        return boundary_polygons(geometry["geometry"])
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return list(geometry["coordinates"])
    raise ValueError(f"not a polygon boundary: {geometry['type']}")


def in_boundary(lat: float, lon: float, polygons: list[list[list[list[float]]]]) -> bool:
    """Even-odd ray test over every ring, so holes and separate parts both work."""
    inside = False
    for polygon in polygons:
        for ring in polygon:
            for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
                if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
                    inside = not inside
    return inside


def utm_epsg(lon: float) -> int:
    """NAD83 / UTM zone EPSG for a CONUS longitude -- the CRS NAIP is served in."""
    return 26900 + int(math.floor((lon + 180) / 6)) + 1


def tile_index(x: float, y: float, tile_m: float) -> tuple[int, int]:
    return int(math.floor(x / tile_m)), int(math.floor(y / tile_m))


def tile_centre(index: tuple[int, int], tile_m: float) -> tuple[float, float]:
    """The tile's centre; an odd multiple of half a tile, so point_predict cuts exactly this tile."""
    i, j = index
    return (i + 0.5) * tile_m, (j + 0.5) * tile_m


def dilate(indices: Iterable[tuple[int, int]], rings: int = 1) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    for i, j in indices:
        for di in range(-rings, rings + 1):
            for dj in range(-rings, rings + 1):
                out.add((i + di, j + dj))
    return out


# ---------------------------------------------------------------------------
# Prediction ids
# ---------------------------------------------------------------------------
#
# A prediction's id names what made it and where it is:
#
#     pred-{model}{imagery}-{cell}     e.g. pred-4ab2n22-0744zky4dx9z
#
# ``model`` is the first four hex digits of sha1(run_id); ``imagery`` the
# imagery family's initial and two-digit year (``naip2022-...`` -> ``n22``);
# ``cell`` the Web Mercator z28 cell of the detection's own position (the staged
# latitude/longitude, before any position correction), as its Morton (z-order)
# code in twelve lower-case Crockford base32 digits.  So the same model on the
# same imagery mints the same id for the same detection on every run, and two
# detections near each other share a long id prefix.
#
# Why: the published blocks and projections are mostly tree_id, and the old
# ``pred-`` + 20 hex digits of sha1(run|imagery|chip|prediction) were 80 bits
# of noise a row that no encoding can shrink.  Measured on the 22 world blocks
# around San Francisco and Baltimore (2026-12-10, 1.65M predictions of 1.91M
# rows): tree_id 20.6 MB -> 8.8 MB, the blocks 39.9 MB -> 28.2 MB (-29%).
# The id stays 25 characters, so the worker's string heap does not grow.
#
# Unique: a z28 cell is 15 cm a side at the equator (11 cm in Boston), and
# detections of one run on one year's imagery are never closer than 0.6 m
# (peak suppression within a tile, seam dedup across tiles; 14M staged rows of
# four cities, 2026-12-10).  mint_ids refuses a file where two rows share an
# id rather than publishing either.

#: The Web Mercator zoom of the cell a prediction id names.
ID_ZOOM = 28
#: Base32 digits of the cell's 2 * ID_ZOOM-bit Morton code.
ID_CELL_DIGITS = (2 * ID_ZOOM + 4) // 5
CROCKFORD = "0123456789abcdefghjkmnpqrstvwxyz"
MODEL_CODE_DIGITS = 4
_IMAGERY = re.compile(r"^([a-z]+)(\d{4})(?:-|$)")
_MERCATOR_MAX_LAT = 85.05112878


def model_code(run_id: str) -> str:
    """The run's four-hex-digit code in its predictions' ids."""
    return hashlib.sha1(str(run_id).encode("utf-8")).hexdigest()[:MODEL_CODE_DIGITS]


def imagery_code(imagery_version: str) -> str:
    """``naip2022-ada3b894f962`` -> ``n22``: the family's initial and the year.
    The scene hash is left out: one year's tiles of a place come from one
    scene, and a re-cut of the same flight should keep its detections' ids."""
    match = _IMAGERY.match(str(imagery_version))
    if not match:
        raise ValueError(f"imagery version {imagery_version!r} is not <family><year>[-...]")
    return f"{match.group(1)[0]}{match.group(2)[2:]}"


def _spread_bits(v):
    """Each of the low 32 bits of *v* (uint64) moved to an even position."""
    import numpy as np

    v = v & np.uint64(0x00000000FFFFFFFF)
    for shift, mask in ((16, 0x0000FFFF0000FFFF), (8, 0x00FF00FF00FF00FF), (4, 0x0F0F0F0F0F0F0F0F),
                        (2, 0x3333333333333333), (1, 0x5555555555555555)):
        v = (v | (v << np.uint64(shift))) & np.uint64(mask)
    return v


def _compact_bits(v):
    """The inverse of _spread_bits: the even bits of *v*, packed."""
    import numpy as np

    v = v & np.uint64(0x5555555555555555)
    for shift, mask in ((1, 0x3333333333333333), (2, 0x0F0F0F0F0F0F0F0F), (4, 0x00FF00FF00FF00FF),
                        (8, 0x0000FFFF0000FFFF), (16, 0x00000000FFFFFFFF)):
        v = (v | (v >> np.uint64(shift))) & np.uint64(mask)
    return v


def cell_codes(latitudes, longitudes, zoom: int = ID_ZOOM) -> list[str]:
    """The z-order code of each position's Web Mercator cell at *zoom*."""
    import numpy as np

    lat = np.clip(np.asarray(latitudes, dtype=np.float64), -_MERCATOR_MAX_LAT, _MERCATOR_MAX_LAT)
    lon = np.asarray(longitudes, dtype=np.float64)
    if not (np.isfinite(lat).all() and np.isfinite(lon).all()):
        raise ValueError("a prediction without a finite position has no id")
    n = float(2 ** zoom)
    x = np.clip(np.floor((lon + 180.0) / 360.0 * n), 0, n - 1).astype(np.uint64)
    s = np.sin(np.radians(lat))
    y = np.clip(np.floor((0.5 - np.log((1 + s) / (1 - s)) / (4 * np.pi)) * n), 0, n - 1).astype(np.uint64)
    z = (_spread_bits(x) << np.uint64(1)) | _spread_bits(y)
    digits = (2 * zoom + 4) // 5
    idx = np.stack([(z >> np.uint64(5 * k)) & np.uint64(31) for k in range(digits - 1, -1, -1)], axis=1)
    chars = np.array(list(CROCKFORD))[idx.astype(np.intp)]
    return chars.view(f"<U{digits}").ravel().tolist() if len(chars) else []


def decode_cell(code: str, zoom: int = ID_ZOOM) -> tuple[float, float]:
    """(latitude, longitude) of the centre of the cell *code* names: for reading an id."""
    import numpy as np

    z = 0
    for ch in code:
        z = z * 32 + CROCKFORD.index(ch)
    x = int(_compact_bits(np.uint64(z) >> np.uint64(1)))
    y = int(_compact_bits(np.uint64(z)))
    n = 2 ** zoom
    lon = (x + 0.5) / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 0.5) / n))))
    return lat, lon


def prediction_ids(run_ids, imagery_versions, latitudes, longitudes) -> list[str]:
    """The id of each (run, imagery, position)."""
    prefixes: dict[tuple[str, str], str] = {}
    out = []
    for run, imagery, cell in zip(run_ids, imagery_versions, cell_codes(latitudes, longitudes)):
        key = (run, imagery)
        if key not in prefixes:
            prefixes[key] = f"{ID_PREFIX}{model_code(run)}{imagery_code(imagery)}-"
        out.append(prefixes[key] + cell)
    return out


def prediction_id(run_id: str, imagery_version: str, latitude: float, longitude: float) -> str:
    return prediction_ids([run_id], [imagery_version], [latitude], [longitude])[0]


def parse_prediction_id(tree_id: str) -> dict[str, Any]:
    """What an id says: its model code, imagery code and cell centre."""
    head, _, cell = tree_id.removeprefix(ID_PREFIX).partition("-")
    lat, lon = decode_cell(cell)
    return {"model": head[:MODEL_CODE_DIGITS], "imagery": head[MODEL_CODE_DIGITS:],
            "latitude": lat, "longitude": lon}


class DuplicatePredictionIds(ValueError):
    pass


MINT_ROWS = 500_000  # as Python strings at a time


def mint_ids(table):
    """*table* (staged) with every tree_id minted from its own row, refusing two
    rows that share one."""
    import pyarrow as pa
    import pyarrow.compute as pc

    ids = pa.chunked_array([
        pa.array(prediction_ids(
            piece.column("run_id").to_pylist(), piece.column("imagery_version").to_pylist(),
            piece.column("latitude").to_numpy(), piece.column("longitude").to_numpy(),
        ), type=pa.string())
        for piece in (table.slice(k, MINT_ROWS) for k in range(0, len(table), MINT_ROWS))
    ], type=pa.string())
    counts = pc.value_counts(ids)
    repeated = counts.filter(pc.greater(counts.field("counts"), 1))
    if len(repeated):
        shown = ", ".join(str(v["values"]) for v in repeated.to_pylist()[:5])
        raise DuplicatePredictionIds(
            f"{len(repeated)} prediction ids name more than one row ({shown}): two detections of one "
            f"run and imagery within one z{ID_ZOOM} cell; drop the duplicates before writing")
    return table.set_column(table.schema.get_field_index("tree_id"), "tree_id", ids)


def staged_detections(tiles: list[tuple[Any, dict[str, Any]]], table):
    """One batch of ``TileStore.tables`` as staged columns (no id yet), ``tile`` kept."""
    import pyarrow as pa
    import pyarrow.compute as pc

    of_tile = {
        "city": [str(r["city"]).upper() for _, r in tiles],
        "run_id": [str(r["predictionLayer"]["runId"]) for _, r in tiles],
        "imagery_version": [str(r["imageryVersion"]) for _, r in tiles],
    }
    rows = table["tile"].combine_chunks()
    # Only the model's own crown head is a width; a null or zero one is none.
    crown = pc.if_else(
        pc.and_(pc.equal(table["crown_width_method"], MODEL_CROWN_METHOD), pc.not_equal(table["crown_width_m"], 0.0)),
        table["crown_width_m"], pa.scalar(None, pa.float64()))
    nulls = pa.nulls(len(table), pa.string())
    columns = {
        "tree_id": nulls, "crown_width_m": crown, "leaf_habit": nulls,
        **{name: pa.array(values, pa.string()).take(rows) for name, values in of_tile.items()},
    }
    return pa.table({**{c: columns[c] if c in columns else table[c] for c in STAGED_COLUMNS}, "tile": rows})


# ---------------------------------------------------------------------------
# Leaf habit
# ---------------------------------------------------------------------------


def taxon_habit(is_evergreen: bool | None, tree_form: str | None) -> str | None:
    """One enrichment row's habit: deciduous, conifer (an evergreen conifer) or
    evergreen (broadleaf).  A larch is a conifer that drops its needles, so
    the leaf decides first."""
    if is_evergreen is None:
        return None
    if not is_evergreen:
        return DECIDUOUS
    return CONIFER if tree_form == "conifer" else EVERGREEN


def habit_lookup(rows: Iterable[tuple[str, bool | None, str | None]]) -> tuple[dict[str, str], dict[str, str]]:
    """(species -> habit, genus -> habit) from enrichment (species, is_evergreen,
    tree_form) rows.  A genus has a habit only when every species of it with
    one agrees: Acer is deciduous, Pinus a conifer, Quercus nothing (live oak
    and red oak)."""
    species: dict[str, str] = {}
    genera: dict[str, set[str]] = {}
    for name, is_evergreen, tree_form in rows:
        habit = taxon_habit(is_evergreen, tree_form)
        if not name or habit is None:
            continue
        species[name] = habit
        genera.setdefault(name.split()[0], set()).add(habit)
    return species, {g: next(iter(h)) for g, h in genera.items() if len(h) == 1}


def load_habits(source: str) -> tuple[dict[str, str], dict[str, str]]:
    import duckdb

    return habit_lookup(duckdb.execute(
        f"select species, is_evergreen, tree_form from read_parquet('{source}')"
    ).fetchall())


def name_habit(name: str | None, species: dict[str, str], genera: dict[str, str]) -> str | None:
    """A model label's habit: the species row, else its genus's (``Malus genus``
    and species the enrichment table lacks), else None (``__vegetation_...``)."""
    if not name or name.startswith("_"):
        return None
    return species.get(name) or genera.get(name.split()[0])


DEFAULT_HABIT_SHARE = 0.7


def leaf_habits(table, species: dict[str, str], genera: dict[str, str], min_share: float = DEFAULT_HABIT_SHARE):
    """Each detection's leaf habit from its top candidates (``settle.leaf_habits``).

    The North Shore corridor (v19, 2026-11) at 0.7: 92% deciduous, 2.5%
    conifer, 0.1% evergreen, 6% no call; requiring every candidate to agree
    called no conifer at all, since a white pine's top five nearly always hold
    a broadleaf.
    """
    ranks = range(1, tile_store.CANDIDATES + 1)
    return settle.leaf_habits(
        [table[f"candidate_{k}"] for k in ranks],
        [table[f"candidate_{k}_confidence"].to_numpy() for k in ranks],
        lambda name: name_habit(name, species, genera), min_share,
        conifer=CONIFER, deciduous=DECIDUOUS, evergreen=EVERGREEN,
    )


def dedup_cells(lat: float, lon: float, cell_lat_deg: float, cell_lon_deg: float) -> list[tuple[str, int, int]]:
    """The four half-cell-staggered merge cells of a point (tree_dedup.preql's
    ``cell_a``..``cell_d``): two rows sharing any one are merge candidates."""
    return [
        (name, math.floor(lon / cell_lon_deg + dx), math.floor(lat / cell_lat_deg + dy))
        for name, dx, dy in (("a", 0, 0), ("b", 0.5, 0), ("c", 0, 0.5), ("d", 0.5, 0.5))
    ]


def absorbed_flags(
    predictions: list[tuple[float, float]], trees: list[tuple[float, float]],
    cell_lat_deg: float, cell_lon_deg: float,
) -> list[bool]:
    """Whether each (lat, lon) prediction shares a merge cell with a published
    tree -- the merge then folds it into that tree and it never shows as its
    own.  Published positions stand in for the raw ones the build keys on."""
    occupied = {c for lat, lon in trees for c in dedup_cells(lat, lon, cell_lat_deg, cell_lon_deg)}
    return [
        any(c in occupied for c in dedup_cells(lat, lon, cell_lat_deg, cell_lon_deg))
        for lat, lon in predictions
    ]


def cell_degrees(city: str, ingest_path: Path = INGEST_PATH) -> tuple[float, float]:
    """(lat, lon) degrees of the city's merge cell, as shared/ingest.py's
    cell_degrees computes them; the literals are read, not imported."""
    from tree_predictions.point_predict import module_literals

    found = module_literals(("DEDUP_CELL_METRES", "CITY_BOUNDS"), ingest_path)
    metres = found["DEDUP_CELL_METRES"][city]
    lat_min, lat_max, _, _ = found["CITY_BOUNDS"][city]
    lat = math.radians((lat_min + lat_max) / 2)
    return metres / 111320.0, metres / (111320.0 * math.cos(lat))


def staged_schema():
    import pyarrow as pa

    return pa.schema([
        ("tree_id", pa.string()), ("city", pa.string()), ("latitude", pa.float64()),
        ("longitude", pa.float64()), ("genus", pa.string()), ("species", pa.string()),
        ("score", pa.float64()), ("crown_width_m", pa.float64()), ("run_id", pa.string()),
        ("imagery_version", pa.string()), ("species_confidence", pa.float64()),
        ("genus_confidence", pa.float64()), ("leaf_habit", pa.string()),
    ])


def staged_table(rows: list[dict[str, Any]]):
    import pyarrow as pa

    return pa.Table.from_pylist([{c: r.get(c) for c in STAGED_COLUMNS} for r in rows], schema=staged_schema())


def conform_staged(table):
    """*table* in the staged schema: a column an older file lacks (``leaf_habit``)
    is added as nulls, one this module no longer writes is dropped."""
    import pyarrow as pa

    schema = staged_schema()
    columns = [
        table.column(f.name).cast(f.type) if f.name in table.schema.names else pa.nulls(len(table), f.type)
        for f in schema
    ]
    return pa.Table.from_arrays(columns, schema=schema)


# ---------------------------------------------------------------------------
# Tiles
# ---------------------------------------------------------------------------

# A staged file holds one row group per Web Mercator tile at this zoom, about
# 4 km across in the US: at most ~200,000 trees, under 10 MB.  A world tile
# (z11) holds sixteen of them; a reader that wants part of one fetches only
# the row groups that reach it, so the groups have to be ground.
TILE_ZOOM = 13
# retile reads this many rows into memory at a time.
RETILE_BUCKET_ROWS = 2_000_000


def map_tiles(latitudes, longitudes, zoom: int = TILE_ZOOM):
    """The Web Mercator tile of each position, as one int64: row, then column."""
    import numpy as np

    n = 1 << zoom
    lat = np.radians(np.clip(np.asarray(latitudes, dtype=float), -_MERCATOR_MAX_LAT, _MERCATOR_MAX_LAT))
    x = (np.asarray(longitudes, dtype=float) + 180.0) / 360.0 * n
    y = (1.0 - np.arcsinh(np.tan(lat)) / np.pi) / 2.0 * n
    x, y = (np.clip(np.floor(v), 0, n - 1).astype(np.int64) for v in (x, y))
    return y * n + x


def table_tiles(table):
    return map_tiles(table.column("latitude").to_numpy(), table.column("longitude").to_numpy())


def staged_writer(target: Path):
    import pyarrow.parquet as pq

    return pq.ParquetWriter(target, staged_schema(), compression="zstd")


def write_tiles(writer, table) -> None:
    """Append *table* to *writer*, one row group per map tile, rows by id in each
    (an id ends in its z28 cell, so neighbours stay together)."""
    import numpy as np
    import pyarrow as pa

    table = conform_staged(table)
    tiles = table_tiles(table)
    order = np.argsort(tiles, kind="stable")
    cuts = np.flatnonzero(np.diff(tiles[order])) + 1
    for rows in np.split(order, cuts):
        if len(rows):
            group = table.take(pa.array(rows)).sort_by("tree_id")
            writer.write_table(group, row_group_size=len(group))


def retile_file(source: Path, target: Path, bucket_rows: int = RETILE_BUCKET_ROWS) -> int:
    """Rewrite the staged file *source* as *target*, one row group per map tile,
    without holding it: the rows go to one spill file per run of tiles first."""
    import tempfile

    import numpy as np
    import pyarrow as pa
    import pyarrow.parquet as pq

    if target.resolve() == source.resolve():
        raise ValueError(f"{target} is the file being read")
    total = 0
    with tempfile.TemporaryDirectory(dir=target.parent) as spill, pq.ParquetFile(source) as staged:
        counts: dict[int, int] = {}
        for batch in staged.iter_batches(columns=["latitude", "longitude"]):
            for tile, rows in zip(*np.unique(table_tiles(batch), return_counts=True)):
                counts[int(tile)] = counts.get(int(tile), 0) + int(rows)
        # Whole tiles to a bucket, in tile order, so a tile is never in two.
        tiles = np.array(sorted(counts), dtype=np.int64)
        before = np.cumsum([0] + [counts[int(t)] for t in tiles])[:-1]
        bucket_of = before // bucket_rows
        buckets = [Path(spill) / f"{b}.parquet" for b in np.unique(bucket_of)]
        index = {int(b): k for k, b in enumerate(np.unique(bucket_of))}
        writers = [pq.ParquetWriter(path, staged_schema()) for path in buckets]
        try:
            for batch in staged.iter_batches(batch_size=500_000):
                table = conform_staged(pa.Table.from_batches([batch]))
                own = bucket_of[np.searchsorted(tiles, table_tiles(table))]
                for b in np.unique(own):
                    writers[index[int(b)]].write_table(table.filter(pa.array(own == b)))
        finally:
            for writer in writers:
                writer.close()
        with staged_writer(target) as writer:
            for path in buckets:
                table = pq.read_table(path)
                write_tiles(writer, table)
                total += len(table)
        if total != staged.metadata.num_rows:
            raise RuntimeError(f"{source} has {staged.metadata.num_rows} rows, {total} were written")
    return total


# ---------------------------------------------------------------------------
# Patching
# ---------------------------------------------------------------------------


def tile_codes(i: Any, j: Any):
    """One int64 per (i, j) tile index, for vectorised membership."""
    import numpy as np

    return (np.asarray(i, dtype=np.int64) << 32) + (np.asarray(j, dtype=np.int64) & 0xFFFFFFFF)


def covered_codes(covered: set[tuple[int, int]]):
    """The codes (tile_codes) of the covered tiles, and of the ring of tiles around them."""
    import numpy as np

    empty = np.array([], dtype=np.int64)
    ring = dilate(covered, 1) - covered
    return (tile_codes(*zip(*covered)) if covered else empty), (tile_codes(*zip(*ring)) if ring else empty)


def patch_onto(base, new, ground, epsg: int, tile_m: float, seam_radius_m: float):
    """*base* (a staged table) with every row on the covered *ground*
    (``covered_codes``) replaced by *new*, a staged table already thresholded
    and seam-deduped among itself.

    Tiles are this run's grid (*epsg*, *tile_m*), so *base* may come from any
    earlier run or plan.  Base rows in the ring of tiles around the patch are
    seam-deduped against the new rows (the higher score stays); every other
    base row is kept untouched.  Returns (table, stats).
    """
    import numpy as np
    import pyarrow as pa
    from pyproj import Transformer

    base, new = conform_staged(base), conform_staged(new)
    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    xs, ys = forward.transform(base.column("longitude").to_numpy(), base.column("latitude").to_numpy())
    codes = tile_codes(np.floor(np.asarray(xs) / tile_m), np.floor(np.asarray(ys) / tile_m))
    inside, edge = (np.isin(codes, part) for part in ground)

    contest = pa.concat_tables([new, base.filter(pa.array(edge))])
    is_new = np.arange(len(contest)) < len(new)  # base rows never clash with each other, nor new ones
    keep = settle.seam_survivors(
        contest.column("latitude").to_numpy(), contest.column("longitude").to_numpy(),
        contest.column("score").to_numpy(), is_new, seam_radius_m)
    table = pa.concat_tables([base.filter(pa.array(~inside & ~edge)), contest.filter(pa.array(keep))])
    kept_new = int((keep & is_new).sum())
    stats = {
        "base": len(base), "replaced": int(inside.sum()),
        "edgeBaseDropped": int((~keep & ~is_new).sum()),
        "newDroppedAtEdge": len(new) - kept_new,
        "new": kept_new, "rows": len(table),
    }
    return table, stats


# The ground the imagery no longer shows: a construction site cleared since the
# flight, a building that went up.  One GeoJSON file per mask, each feature a
# polygon with ``city`` (the staged file it applies to; omit for every city),
# ``reason`` and ``source``.  Every staged file assemble or mask writes drops the
# rows inside, so a rerun, a patch or a new model never brings them back.
MASKS_DIR = Path(__file__).resolve().parents[2] / "prediction_masks"


def load_masks(directory: Path | str | None = MASKS_DIR) -> list[dict[str, Any]]:
    """The mask features under *directory*: ``{"id", "polygons", "bbox"}``
    each. A mask is ground, so it applies to every staged tile it covers; its
    ``city`` property only says where it was drawn."""
    if directory is None or str(directory) == "none":
        return []
    masks = []
    for path in sorted(Path(directory).glob("*.geojson")):
        data = json.loads(path.read_text(encoding="utf-8"))
        features = data["features"] if data.get("type") == "FeatureCollection" else [data]
        for n, feature in enumerate(features):
            props = feature.get("properties") or {}
            polygons = boundary_polygons(feature)
            points = [p for polygon in polygons for ring in polygon for p in ring]
            lons, lats = [p[0] for p in points], [p[1] for p in points]
            masks.append({
                "id": f"{path.stem}#{props.get('name') or n}", "polygons": polygons,
                "bbox": (min(lats), max(lats), min(lons), max(lons)),
            })
    return masks


def apply_masks(table, masks: list[dict[str, Any]]):
    """*table* (staged) without the rows inside any mask; (table, {mask id: rows dropped})."""
    import numpy as np
    import pyarrow as pa

    if not masks or len(table) == 0:
        return table, {}
    lat = table.column("latitude").to_numpy(zero_copy_only=False)
    lon = table.column("longitude").to_numpy(zero_copy_only=False)
    drop = np.zeros(len(table), dtype=bool)
    dropped: dict[str, int] = {}
    for mask in masks:
        lat0, lat1, lon0, lon1 = mask["bbox"]
        candidates = np.flatnonzero((lat >= lat0) & (lat <= lat1) & (lon >= lon0) & (lon <= lon1) & ~drop)
        hits = [k for k in candidates if in_boundary(float(lat[k]), float(lon[k]), mask["polygons"])]
        drop[hits] = True
        dropped[mask["id"]] = len(hits)
    return table.filter(pa.array(~drop)), dropped


def write_masked(table, target: Path, masks: list[dict[str, Any]], out: Path) -> int:
    """Write *table* minus the masked rows to *target*, every id minted from its
    row (mint_ids: a base from before the current id format is re-minted, and a
    collision refuses the file); the counts go to <out>/mask.json."""
    table, dropped = apply_masks(table, masks)
    try:
        table = mint_ids(table)
    except DuplicatePredictionIds as error:
        raise SystemExit(str(error)) from error
    with staged_writer(target) as writer:
        write_tiles(writer, table)
    (out / "mask.json").write_text(json.dumps({"dropped": dropped, "rows": len(table)}, indent=1) + "\n",
                                   encoding="utf-8")
    if masks:
        print(f"masks: {sum(dropped.values())} rows dropped ("
              + ", ".join(f"{k} {v}" for k, v in dropped.items()) + ")", file=sys.stderr)
    return len(table)


def fetch_base(source: str, base_path: Path) -> None:
    """Copy a staged parquet (path or URL) to *base_path*."""
    if source.startswith(("http://", "https://")):
        # The bucket serves max-age=3600: a cache-buster, or the base can be an hour stale.
        urllib.request.urlretrieve(f"{source}{'&' if '?' in source else '?'}cb={int(time.time())}", base_path)
    elif Path(source).resolve() != base_path.resolve():
        base_path.write_bytes(Path(source).read_bytes())


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def run_config_path(artifacts: Path, run: str, city: str) -> Path:
    """The run's config for *city*: `config-{city}.json`, or, for a run that
    trained the city on named NAIP flights only (DC's `config-uswas-naip-2023`
    and `-2025`), the newest flight's.  The fields read from it (chip size,
    resolution, the run's threshold) are the run's, not the flight's."""
    run_dir = artifacts / "runs" / run
    plain = run_dir / f"config-{city.lower()}.json"
    if plain.exists():
        return plain
    flights = sorted(run_dir.glob(f"config-{city.lower()}-naip-[0-9][0-9][0-9][0-9].json"))
    if flights:
        return flights[-1]
    raise SystemExit(f"{plain} not found; is {run} a run with a {city} config?")


def run_config(artifacts: Path, run: str, city: str) -> dict[str, Any]:
    """The config a run predicts *city* with.  A city the run never trained a
    config for, only evaluated (Baltimore's `validation-usbal-naip-2023`, a
    review cohort scored by the run), takes that cohort's config, the one the
    Predictor itself loads (`point_predict.city_cohort`)."""
    from tree_predictions.point_predict import city_cohort, own_cohorts, release_config, release_directory

    directory = release_directory(artifacts, run)
    if directory is not None:
        from urban_tree_ml.model_release import read_release

        return release_config(read_release(directory, verify_weights=False))
    try:
        return json.loads(run_config_path(artifacts, run, city).read_text(encoding="utf-8"))
    except SystemExit:
        cohort = city_cohort(own_cohorts(artifacts / "runs" / run), city)
        if cohort is None:
            raise
        return json.loads(cohort.read_text(encoding="utf-8"))["config"]


def run_geometry(artifacts: Path, run: str, city: str) -> tuple[float, float]:
    """(tile_m, run threshold) from the run's own config, without loading the model."""
    config = run_config(artifacts, run, city)
    imagery = config["imagery"]
    return int(imagery["chip_pixels"]) * float(imagery["resolution_m"]), float(config["evaluation"]["confidence_threshold"])


def run_chip_pixels(artifacts: Path, run: str, city: str) -> int:
    return int(run_config(artifacts, run, city)["imagery"]["chip_pixels"])


def published_points(city: str) -> list[tuple[float, float]]:
    import duckdb

    url = PARQUET_URL.format(code=city.lower())
    return duckdb.execute(
        f"select latitude, longitude from read_parquet('{url}') "
        "where latitude is not null and longitude is not null and data_source not like 'PREDICTED_%'"
    ).fetchall()


def skip_tiles(plans: Iterable[str | Path], epsg: int, tile_m: float) -> set[tuple[int, int]]:
    """The tiles of earlier plans, on this grid: what a fill plan leaves out
    because another run already predicted it.  A plan on another grid would
    not line up tile for tile, so it is refused rather than approximated."""
    tiles: set[tuple[int, int]] = set()
    for path in plans:
        other = json.loads(Path(path).read_text(encoding="utf-8"))
        if int(other["epsg"]) != epsg or float(other["tileM"]) != tile_m:
            raise SystemExit(f"{path} is on EPSG:{other['epsg']} {other['tileM']} m tiles, "
                             f"not this plan's EPSG:{epsg} {tile_m} m; cannot skip its tiles")
        tiles.update((int(t["i"]), int(t["j"])) for t in other["tiles"])
    return tiles


def plan(args: argparse.Namespace) -> int:
    from pyproj import Transformer

    city = args.city.upper()
    artifacts = Path(args.artifacts)
    from tree_predictions.point_predict import release_directory

    if getattr(args, "release", None):
        args.run = args.release
    directory = release_directory(artifacts, args.run, required=bool(getattr(args, "release", None)))
    if directory is not None:
        from urban_tree_ml.model_release import read_release

        release = read_release(directory, verify_weights=False)
        pixels = release.chip_pixels
        tile_m, run_threshold = pixels * release.resolution_m, release.confidence_threshold
    else:
        tile_m, run_threshold = run_geometry(artifacts, args.run, city)
        pixels = run_chip_pixels(artifacts, args.run, city)
    block = block_tiles(pixels, args.margin)
    if block > MAX_BLOCK_TILES:
        raise SystemExit(f"--margin {args.margin} needs blocks of {block} x {block} tiles; "
                         "pick a margin whose windows tile a few tiles (64 or 128 px of 512)")
    points = published_points(city)
    if not points:
        raise SystemExit(f"{city} has no published trees to plan around")
    envelopes, territory = city_boxes()
    lon_mid = sorted(p[1] for p in points)[len(points) // 2]
    imagery = None
    if getattr(args, "imagery", None):
        # Not NAIP: a local catalog of national orthophoto sheets, whose own
        # CRS is the grid (point_predict.LocalCatalog).
        from tree_predictions.point_predict import LOCAL_CATALOG_PREFIX, local_catalog

        imagery = LOCAL_CATALOG_PREFIX + str(Path(args.imagery).resolve())
        epsg = local_catalog(imagery).epsg
    else:
        epsg = utm_epsg(lon_mid)
    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    back = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    xs, ys = forward.transform([p[1] for p in points], [p[0] for p in points])
    marked = {tile_index(x, y, tile_m) for x, y in zip(xs, ys)}
    boundary = polygons = None
    if args.boundary:
        boundary = json.loads(Path(args.boundary).read_text(encoding="utf-8"))
        polygons = boundary_polygons(boundary)
    if args.fill:
        if not polygons:
            raise SystemExit("--fill plans every tile inside --boundary; pass one")
        ring_points = [point for polygon in polygons for ring in polygon for point in ring]
        bxs, bys = forward.transform([p[0] for p in ring_points], [p[1] for p in ring_points])
        (i0, j0), (i1, j1) = tile_index(min(bxs), min(bys), tile_m), tile_index(max(bxs), max(bys), tile_m)
        candidates = {(i, j) for i in range(i0, i1 + 1) for j in range(j0, j1 + 1)}
    else:
        candidates = dilate(marked, args.rings)
    ours = family_ground(predicted_cities(), envelopes, territory)
    skipped = skip_tiles(args.skip_plan or [], epsg, tile_m)
    tiles = []
    for index in sorted(candidates - skipped):
        cx, cy = tile_centre(index, tile_m)
        lon, lat = back.transform(cx, cy)
        if ours(lat, lon) and (
            polygons is None or in_boundary(lat, lon, polygons)
        ):
            tiles.append({"i": index[0], "j": index[1], "lat": lat, "lon": lon})
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        "city": city, "run": args.run, "epsg": epsg, "tileM": tile_m, "resolutionM": tile_m / pixels,
        "chipPixels": pixels, "rings": args.rings,
        "runThreshold": run_threshold, "publishedTrees": len(points),
        "markedTiles": len(marked), "fill": bool(args.fill), "boundary": boundary,
        "contextMarginPx": args.margin, "blockTiles": block,
        "skipPlans": [str(path) for path in args.skip_plan or []], "tiles": tiles,
    }
    if imagery:
        manifest["imagery"] = imagery
    if directory is not None:
        from urban_tree_ml.model_release import digest

        manifest["modelReleaseSha256"] = digest(directory / "release.json")
    plan_path = out / "plan.json"
    if plan_path.exists() and (out / "tiles").exists():
        previous = json.loads(plan_path.read_bytes())
        if (previous["run"], previous.get("modelReleaseSha256")) != (
            args.run, manifest.get("modelReleaseSha256")
        ):
            raise ValueError("existing prediction tiles belong to a different model; use a new output directory")
    (out / "plan.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    area_km2 = len(tiles) * tile_m * tile_m / 1e6
    print(f"{city}: {len(tiles)} tiles (~{area_km2:.0f} km2) around {len(points)} published trees; "
          f"at ~1.5 s/tile on a CPU about {len(tiles) * 1.5 / 3600:.1f} h", file=sys.stderr)
    return 0


SHARD_BLOCK = 4
# A plan without ``contextMarginPx`` was started on a quarter-tile margin, every
# tile its own block; continuing it must not change how its tiles are predicted.
LEGACY_MARGIN_PX, MAX_BLOCK_TILES = 128, 7


def plan_blocks(manifest: dict[str, Any]) -> tuple[int, int]:
    """(context margin in pixels, block side in tiles) a plan is predicted with."""
    return int(manifest.get("contextMarginPx", LEGACY_MARGIN_PX)), int(manifest.get("blockTiles", 1))


def block_of(tile: dict[str, Any], block: int) -> tuple[int, int]:
    return tile["i"] // block, tile["j"] // block


def block_position(tile: dict[str, Any], block: int) -> tuple[int, int]:
    """A tile's (column, row) in its block, row 0 the northmost (j grows north)."""
    return tile["i"] % block, block - 1 - tile["j"] % block


def block_units(todo: list[dict[str, Any]], block: int) -> list[list[dict[str, Any]]]:
    """*todo* grouped into the blocks predicted together, in the order *todo*
    first reaches each."""
    units: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for tile in todo:
        units.setdefault(block_of(tile, block), []).append(tile)
    return list(units.values())


def parse_shard(value: str) -> tuple[int, int]:
    """``K/N`` (1-based) as (k, n)."""
    try:
        k, n = (int(part) for part in value.split("/"))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"expected K/N, got {value!r}") from error
    if not 1 <= k <= n:
        raise argparse.ArgumentTypeError(f"shard {value!r}: K runs from 1 to N")
    return k, n


def in_shard(tile: dict[str, Any], shard: tuple[int, int] | None, block: int = 1) -> bool:
    """Whether *tile* is shard K of N's.  Squares of about 4 x 4 tiles go to the
    shards in turn along both axes, so the N processes of one run take disjoint
    tiles and each still walks neighbours, whose imagery it then already holds.
    The squares are whole prediction blocks (*block* tiles a side), which one
    process must predict together."""
    if shard is None:
        return True
    k, n = shard
    side = block * max(1, SHARD_BLOCK // block)
    return (tile["i"] // side + tile["j"] // side) % n == k - 1


def prediction_pending(store: TileStore, key: tuple[int, int], *, retry_errors: bool = False,
                       refresh_imagery: bool = False) -> bool:
    if key not in store:
        return True
    if not (retry_errors or refresh_imagery):
        return False  # a batch over a large plan would read gigabytes of JSON records to learn nothing
    state = store.state(key)
    if refresh_imagery and state.imagery_cache_version != IMAGERY_CACHE_VERSION:
        return True
    return retry_errors and state.status == "error"


def selected_tiles(tiles: list[dict[str, Any]], tile_list: str | None) -> list[dict[str, Any]]:
    """Optional JSON array of plan record stems, e.g. [\"2084_30525\"]."""
    if tile_list is None:
        return tiles
    requested = json.loads(Path(tile_list).read_text(encoding="utf-8"))
    if not isinstance(requested, list) or not all(isinstance(key, str) for key in requested):
        raise ValueError("--tile-list must contain a JSON array of i_j strings")
    known = {f"{t['i']}_{t['j']}" for t in tiles}
    unknown = set(requested) - known
    if unknown:
        raise ValueError(f"--tile-list contains tiles absent from plan: {sorted(unknown)}")
    requested = set(requested)
    return [t for t in tiles if f"{t['i']}_{t['j']}" in requested]


NETWORK_RETRY_S = 30
NETWORK_RETRY_MAX_S = 300
NETWORK_MARKERS = (
    "NameResolution", "getaddrinfo", "Failed to resolve", "Could not resolve host",
    "Max retries exceeded", "timed out", "Timeout was reached", "Connection reset", "Connection aborted",
    # Planetary Computer throttling a run that reads ahead: wait it out, never
    # record it against the tile.  An overloaded STAC API also answers with a
    # page that is not a STAC object.
    "rate limited", "Too Many Requests", "does not resolve to a STAC object",
)


def network_failure(error: BaseException) -> bool:
    """Whether *error*, or anything it was raised from, is the network failing
    (a lookup, connect or read that failed or timed out) rather than the tile."""
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (ConnectionError, TimeoutError, socket.gaierror)):
            return True
        if any(marker in str(current) for marker in NETWORK_MARKERS):
            return True
        current = current.__cause__ or current.__context__
    return False


def wait_for_network(attempt: int, deadline: float) -> bool:
    """Sleep before the *attempt*-th retry (30 s doubling to 5 min); False, without
    sleeping, when that would pass the batch deadline."""
    wait = min(NETWORK_RETRY_S * 2 ** attempt, NETWORK_RETRY_MAX_S)
    if time.monotonic() + wait > deadline:
        return False
    time.sleep(wait)
    return True


def tile_record(result: dict[str, Any] | None, *, context: bool, margin: int | None = None) -> dict[str, Any]:
    """A predicted tile's record: the bundle minus its imagery and inventory, what assemble reads.
    *margin* is recorded for a tile predicted in a block of several."""
    if result is None:
        return {"status": "skipped", "imageryCacheVersion": IMAGERY_CACHE_VERSION}
    bundle = result["bundle"]
    return {
        "status": "ok", "context": context, **({"contextMarginPx": margin} if margin else {}),
        "imageryCacheVersion": IMAGERY_CACHE_VERSION,
        "tileId": bundle["tileId"], "chipId": bundle["chipId"], "city": bundle["city"],
        "imageryVersion": bundle["imageryVersion"],
        # The scenes the version digests, which the version cannot be read
        # back into: the run's imagery inventory (run_inventory.py).
        **({"imagery": {"provider": bundle.get("provider"), "sources": result["sources"]}}
           if result.get("sources") else {}),
        "predictionLayer": {
            "runId": bundle["predictionLayer"]["runId"],
            **{k: bundle["predictionLayer"][k] for k in ("modelReleaseSha256", "checkpointSha256", "taxonomyVersion")
               if k in bundle["predictionLayer"]},
            "predictions": [
                {k: p.get(k) for k in (
                    "latitude", "longitude", "genus", "species",
                    "speciesConfidence", "genusConfidence", "speciesTop", "speciesTopConfidence",
                    "centerConfidence", "modelCrownWidthM", "modelCrownWidthMethod",
                )}
                for p in bundle["predictionLayer"]["predictions"]
            ],
        },
    }


def predict(args: argparse.Namespace) -> int:
    from contextlib import ExitStack

    profile = None
    if getattr(args, "profile", False):
        from tree_predictions.prediction_profile import PredictionProfile

        profile = PredictionProfile()
    with ExitStack() as cleanup:
        result = _predict(args, cleanup, profile)
    if profile:
        profile.emit()
    return result


def _predict(args, cleanup, profile) -> int:
    swin = getattr(args, "swin_attention", None)
    native_blocks = getattr(args, "swin_native_blocks", False)
    batch_size = getattr(args, "swin_batch_size", None)
    if batch_size is not None and not native_blocks:
        raise SystemExit("--swin-batch-size requires --swin-native-blocks")
    if native_blocks and not swin:
        raise SystemExit("--swin-native-blocks requires --swin-attention DIR")
    mlp = getattr(args, "swin_mlp", False)
    grid_attention = getattr(args, "swin_grid_attention", False)
    if grid_attention and not swin:
        raise SystemExit("--swin-grid-attention requires --swin-attention DIR")
    if mlp and not swin:
        raise SystemExit("--swin-mlp requires --swin-attention DIR")
    from tree_predictions import point_predict
    from tree_predictions.point_predict import open_predictor, predict_tile, release_directory

    out = Path(args.out)
    if args.sync:
        _sync_or_warn(args, "pull")
    manifest = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    city, run = manifest["city"], manifest["run"]
    artifacts = Path(args.artifacts)
    if expected := manifest.get("modelReleaseSha256"):
        from urban_tree_ml.model_release import digest

        directory = release_directory(artifacts, run, required=True)
        if digest(directory / "release.json") != expected:
            raise ValueError("installed model release differs from plan.json")
    (out / "tiles").mkdir(parents=True, exist_ok=True)
    margin, block = (0, 1) if args.no_context else plan_blocks(manifest)

    store = TileStore(out / "tiles")

    def pending(tile: dict[str, Any]) -> bool:
        return prediction_pending(store, (tile["i"], tile["j"]), retry_errors=args.retry_errors,
                                  refresh_imagery=getattr(args, "refresh_imagery", False))

    shard = getattr(args, "shard", None)
    tiles = [
        t for t in selected_tiles(manifest["tiles"], getattr(args, "tile_list", None)) if in_shard(t, shard, block)
    ]
    todo = [t for t in tiles if pending(t)]
    total = len(tiles)
    print(f"{total - len(todo)}/{total} tiles done; {len(todo)} to go", file=sys.stderr)
    if args.near:
        # Nearest first, so a limited batch is one contiguous block, not a strip
        # along the plan's (i, j) order.
        lat0, lon0 = (float(v) for v in args.near.split(","))
        scale = math.cos(math.radians(lat0))
        todo.sort(key=lambda t: (t["lat"] - lat0) ** 2 + ((t["lon"] - lon0) * scale) ** 2)
    if args.limit:
        todo = todo[: args.limit]
    if not todo:
        return 0
    if getattr(args, "threads", None):
        import torch

        torch.set_num_threads(args.threads)
    predictor = open_predictor(artifacts, run, city, args.device, released=bool(manifest.get("modelReleaseSha256")))
    sparse = bool(swin) or getattr(args, "sparse_classification", False)
    if sparse and (
        block != 3 or not point_predict.supports_sparse_classification(predictor, margin)
    ):
        flag = "--swin-attention" if swin else "--sparse-classification"
        raise SystemExit(f"{flag} needs --device dml, a run checkpoint with "
                         "512 px chips, stride 2, 5-cell NMS and a 64 px context margin")
    if swin:
        from tree_predictions.swin_native import BATCH, enable

        cleanup.callback(predictor.onnx.close_swin)
        enable(predictor, swin, mlp=mlp, grid_attention=grid_attention, blocks=native_blocks,
               batch=batch_size or BATCH)
    if block > 1 and block_tiles(predictor.chip_pixels, margin) != block:
        raise SystemExit(f"plan.json's {block}-tile blocks do not fit a {margin} px margin on "
                         f"{predictor.chip_pixels} px windows; plan again")
    stac_url = str(manifest.get("imagery") or predictor.config.get("imagery", {}).get("stac_url")
                   or "https://planetarycomputer.microsoft.com/api/stac/v1")
    envelopes, territory = city_boxes()
    shared = dict(
        artifacts=artifacts, run=run, year=args.year, stac_url=stac_url, city=city, envelopes=envelopes,
        territory=territory, min_score=args.min_score, threshold=manifest["runThreshold"], coefficients=None,
        readers=None, epsg_hint=int(manifest["epsg"]),
        render=False,  # tile_record keeps the detections, not the image
    )

    def wanted(unit: list[dict[str, Any]]) -> dict[tuple[int, int], tuple[float, float]]:
        return {block_position(tile, block): (tile["lat"], tile["lon"]) for tile in unit}

    def records(unit: list[dict[str, Any]], fetched=None) -> list[dict[str, Any]]:
        """The record of each tile of *unit*: one tile, or the pending tiles of one
        block (from *fetched*, its imagery read ahead, when there is one)."""
        if block == 1:
            (tile,) = unit
            result = predict_tile(predictor, tile["lat"], tile["lon"], context=not args.no_context, **shared)
            return [tile_record(result, context=not args.no_context)]
        positions = list(wanted(unit))
        results = point_predict.predict_block(
            predictor, wanted(unit), tiles=block, margin=margin, fetched=fetched,
            sparse=sparse, **shared,
        )
        return [tile_record(results[position], context=True, margin=margin) for position in positions]

    # The GPU predicts one block while the next blocks' imagery downloads: a
    # block is ~0.6 s of model on a GPU and seconds of reads, so reading one
    # block at a time left the GPU idle nearly all the time.  A failed fetch
    # is not recorded here: the block is fetched again, in the loop below,
    # which waits out a network outage or records the tile's own error.
    units = block_units(todo, block)
    ahead = max(0, getattr(args, "prefetch", 4)) if block > 1 else 0
    fetch_args = {k: shared[k] for k in ("artifacts", "year", "stac_url", "city", "envelopes", "territory",
                                         "epsg_hint")}
    if ahead and point_predict.is_local_catalog(stac_url):
        sheets = point_predict.LocalSheets()
        cleanup.callback(sheets.close)
        fetch_args["sheets"] = sheets
    inflight: dict[int, Any] = {}
    # On DirectML about half a block's time is the CPU's (normalizing windows,
    # stitching, decoding), so blocks overlap: while one is on the GPU, others
    # are before or after it.  Results are taken in order.
    workers = getattr(args, "workers", None) or (3 if getattr(predictor, "onnx", None) is not None else 1)
    workers = workers if ahead else 1
    running: dict[int, Any] = {}

    fetch = point_predict.fetch_block
    write = tile_store.write_part

    def wait_for_image(future):
        return future.result()

    if profile:
        fetch = profile.timed("prefetch", fetch)
        write = profile.timed("write", write)
        wait_for_image = profile.timed("image_wait", wait_for_image)
        records = profile.timed("records", records)

    def run_ahead(index: int) -> None:
        for k in range(index, min(index + workers, len(units))):
            if k not in running and k in inflight and time.monotonic() < deadline:
                running[k] = point_predict.predict_pool(workers).submit(
                    lambda unit, fetched: records(unit, wait_for_image(fetched)), units[k], inflight.pop(k),
                )

    def top_up(index: int) -> None:
        for k in range(index, min(index + workers + ahead, len(units))):
            if k not in inflight and k not in running and time.monotonic() < deadline:
                inflight[k] = point_predict.fetch_pool(ahead).submit(
                    fetch, predictor, wanted(units[k]), tiles=block, margin=margin, **fetch_args,
                )

    if profile:
        profile.start_loop(getattr(predictor, "onnx", None), cleanup)
    deadline = time.monotonic() + args.max_minutes * 60
    done = 0
    offline = False
    with PartWriter(out / "tiles", write=write) as parts:
        for index, unit in enumerate(units):
            if offline or (time.monotonic() > deadline and index not in running):
                break
            fetched = None
            if ahead:
                top_up(index)
            written = None
            if workers > 1:
                run_ahead(index)
                try:
                    written = running.pop(index).result()
                except Exception:
                    written = None  # fetched and predicted again below, as a failed fetch is
            elif ahead:
                try:
                    fetched = wait_for_image(inflight.pop(index))
                except Exception:
                    fetched = None
            name = f"{unit[0]['i']}_{unit[0]['j']}" + (f" and {len(unit) - 1} more of its block" if len(unit) > 1 else "")
            for attempt in itertools.count():
                try:
                    if written is None:
                        written = records(unit, fetched)
                except Exception as error:  # one bad tile must not end the batch
                    fetched = None
                    if network_failure(error):
                        # Not the tile's fault (a machine just woken from sleep has no DNS
                        # for a minute): wait and try the same tile, never record it.
                        print(f"{name}: network unavailable ({error.__class__.__name__}); waiting", file=sys.stderr)
                        if wait_for_network(attempt, deadline):
                            continue
                        offline = True
                        break
                    record = {"status": "error", "error": f"{error.__class__.__name__}: {error}"}
                    print(f"{name}: {record['error']}", file=sys.stderr)
                    written = [record] * len(unit)
                for tile, record in zip(unit, written):
                    parts.add((tile["i"], tile["j"]), record)
                    if profile:
                        profile.tiles[record["status"]] += 1
                parts.flush_if_due()
                done += len(unit)
                break
    for future in (*running.values(), *inflight.values()):
        future.cancel()  # not started yet; one already reading finishes into the cache
    if profile:
        profile.end_loop(getattr(predictor, "onnx", None))
    remaining = len(todo) - done
    if args.sync:
        _sync_or_warn(args, "push")
    print(f"predicted {done} tiles this batch; {remaining} still to go"
          + (" (rerun to continue)" if remaining else ""), file=sys.stderr)
    return 0


def bundle_tables(directory: Path, min_score: float):
    """Reviewer tile bundles, as ``TileStore.tables`` gives a run's own records."""
    tiles, found = [], []
    for path in sorted(directory.rglob("*.json")):
        bundle = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(bundle, dict) and "predictionLayer" in bundle:
            predictions = bundle["predictionLayer"].pop("predictions", None) or []
            found.append(((len(tiles), 0), [p for p in predictions if float(p["centerConfidence"]) >= min_score]))
            tiles.append((None, bundle))
    if tiles:
        table = tile_store.detection_table(found)
        yield tiles, table.append_column("tile", table["i"])


def assemble(args: argparse.Namespace) -> int:
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.from_bundles:
        batches = bundle_tables(Path(args.from_bundles), args.threshold)
    else:
        batches = TileStore(out / "tiles").tables(min_score=args.threshold)
    envelopes, territory = city_boxes()
    # A run covers ground: rows on any predicting city stay (Boston's covers its
    # towns), and each world tile gives every row to the city that holds it.
    boundaries, elsewhere = family_boundaries(predicted_cities(), envelopes, territory)
    city = (args.city or "").upper()
    runs: set[str] = set()
    contexts: set[bool] = set()
    covered: list[tuple[int, int]] = []
    habit_tables = None
    parts, tiles_seen, detections = [], 0, 0
    for tiles, table in batches:
        # A skipped or failed tile has no detections and covers no ground.
        done = [record.get("status", "ok") == "ok" and "predictionLayer" in record for _, record in tiles]
        for (key, record), ok in zip(tiles, done):
            if not ok:
                continue
            tile_city = str(record["city"]).upper()
            city = city or tile_city
            runs.add(record["predictionLayer"]["runId"])
            contexts.add(bool(record.get("context")))
            if tile_city == city and key is not None:
                covered.append(key)
        place = np.cumsum(done) - 1
        kept_tiles = [tile for tile, ok in zip(tiles, done) if ok]
        table = table.set_column(table.schema.get_field_index("tile"), "tile",
                                 pa.array(place[table["tile"].to_numpy()], pa.int64())) if kept_tiles else table.slice(0, 0)
        rows = staged_detections(kept_tiles, table)
        if args.habits != "none" and any(table[f"candidate_{k}"].null_count < len(table)
                                         for k in range(1, tile_store.CANDIDATES + 1)):
            habit_tables = habit_tables or load_habits(args.habits)
            rows = rows.set_column(rows.schema.get_field_index("leaf_habit"), "leaf_habit",
                                   leaf_habits(table, *habit_tables, args.habit_share))
        rows = rows.set_column(rows.schema.get_field_index("tile"), "tile",
                               pc.add(rows["tile"], pa.scalar(tiles_seen, pa.int64())))
        rows = rows.filter(pc.equal(rows["city"], city))
        rows = rows.filter(pa.array(settle.on_ground(
            boundaries, elsewhere, rows["latitude"].to_numpy(), rows["longitude"].to_numpy())))
        tiles_seen += len(kept_tiles)
        detections += len(rows)
        parts.append(rows)
    if len(runs) > 1:
        raise SystemExit(f"bundles from {len(runs)} runs ({', '.join(sorted(runs))}); assemble one run at a time")
    if len(contexts) > 1:
        raise SystemExit("tiles predicted both in context and alone; predict the rest again into a fresh --out")
    rows = pa.concat_tables(parts) if parts else staged_table([]).append_column("tile", pa.array([], pa.int64()))
    del parts
    kept = rows.filter(pa.array(settle.seam_survivors(
        *(rows[c].to_numpy() for c in ("latitude", "longitude", "score", "tile")), args.seam_radius_m)))
    del rows
    habits = {str(v["values"]): v["counts"] for v in pc.value_counts(kept["leaf_habit"]).to_pylist()}
    target = out / f"{city.lower()}_predicted_staging.parquet"
    print(f"{city}: {tiles_seen} tiles, {detections} detections >= {args.threshold}, "
          f"{detections - len(kept)} seam duplicates dropped, {len(kept)} rows; leaf habit "
          + ", ".join(f"{k} {v}" for k, v in sorted(habits.items())), file=sys.stderr)
    masks = load_masks(args.masks)
    write_masked(conform_staged(kept), target, masks, out)
    if not args.from_bundles:
        # The ground this run covered: upload replaces the published rows
        # there, and keeps every other row of the tiles it touches.
        manifest = json.loads((out / "plan.json").read_text(encoding="utf-8"))
        (out / "coverage.json").write_text(json.dumps({
            "epsg": int(manifest["epsg"]), "tileM": float(manifest["tileM"]), "seamRadiusM": args.seam_radius_m,
            "tiles": sorted(set(covered)),
        }) + "\n", encoding="utf-8")
    print(f"-> {target}", file=sys.stderr)
    return 0


def compact(args: argparse.Namespace) -> int:
    tiles, before, after = tile_store.compact(Path(args.out) / "tiles", delete=args.delete)
    print(f"{tiles} JSON tile records rewritten as parquet: {before / 1e6:.1f} MB -> {after / 1e6:.1f} MB"
          + ("; the JSON files are deleted" if args.delete else ""), file=sys.stderr)
    return 0


def mask(args: argparse.Namespace) -> int:
    """Apply the masks to a staged file as it is, without predicting or assembling:
    for a mask added after the city's file was published."""
    return restage(args, require_masks=True, base_name="mask-base.parquet")


def remint(args: argparse.Namespace) -> int:
    """Rewrite a staged file as it is, every id minted from its row: moves a file
    from an older id format to the current one without predicting again.  The
    masks apply as on every write.  ``upload`` then freezes confirmed
    predictions (their old ids retire) and stages it."""
    return restage(args, require_masks=False, base_name="remint-base.parquet")


def retile(args: argparse.Namespace) -> int:
    """Rewrite a staged file as it is, one row group per map tile: moves a file
    written before the tiles to the current layout.  Same rows, same ids, no
    masks; ``upload`` then stages it."""
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    city = args.city.upper()
    source = args.staged
    base_path = out / "retile-base.parquet"
    fetch_base(source, base_path)
    target = out / f"{city.lower()}_predicted_staging.parquet"
    rows = retile_file(base_path, target)
    print(f"{city}: {rows} rows of {source} -> {target} (base kept at {base_path})", file=sys.stderr)
    return 0


def restage(args: argparse.Namespace, *, require_masks: bool, base_name: str) -> int:
    import pyarrow.parquet as pq

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    city = args.city.upper()
    masks = load_masks(args.masks)
    if require_masks and not masks:
        raise SystemExit(f"no masks under {args.masks}")
    source = args.staged
    base_path = out / base_name
    fetch_base(source, base_path)
    base = conform_staged(pq.read_table(base_path))
    target = out / f"{city.lower()}_predicted_staging.parquet"
    rows = write_masked(base, target, masks, out)
    print(f"{city}: {len(base)} rows in {source}, {len(base) - rows} masked -> {rows} rows -> {target} "
          f"(base kept at {base_path})", file=sys.stderr)
    return 0


def overview(args: argparse.Namespace) -> int:
    import duckdb
    from pyproj import Transformer

    out = Path(args.out)
    manifest = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    city, tile_m = manifest["city"], float(manifest["tileM"])
    back = Transformer.from_crs(f"EPSG:{manifest['epsg']}", "EPSG:4326", always_xy=True)

    tiles, detections = [], []
    records = dict(TileStore(out / "tiles").records())
    for k, tile in enumerate(manifest["tiles"]):
        i, j = tile["i"], tile["j"]
        xs = [i * tile_m, (i + 1) * tile_m, (i + 1) * tile_m, i * tile_m]
        ys = [(j + 1) * tile_m, (j + 1) * tile_m, j * tile_m, j * tile_m]
        lons, lats = back.transform(xs, ys)
        record = records.get((i, j)) or {"status": "pending"}
        tiles.append({
            "key": f"{i}_{j}", "lat": round(tile["lat"], 6), "lon": round(tile["lon"], 6),
            # NW, NE, SE, SW: the corner order MapLibre's image sources use.
            "footprint": [[round(x, 6), round(y, 6)] for x, y in zip(lons, lats)],
            "status": record["status"], "tileId": record.get("tileId"),
        })
        for p in (record.get("predictionLayer") or {}).get("predictions") or []:
            detections.append((k, p))

    url = PARQUET_URL.format(code=city.lower())
    published = duckdb.execute(
        # Positions are DECIMAL degrees in the published file; as doubles here.
        f"select latitude::double, longitude::double, data_source from read_parquet('{url}') "
        "where latitude is not null and longitude is not null and data_source not like 'PREDICTED_%'"
    ).fetchall()
    cell_lat, cell_lon = cell_degrees(city)
    flags = absorbed_flags(
        [(p["latitude"], p["longitude"]) for _, p in detections],
        [(lat, lon) for lat, lon, _ in published], cell_lat, cell_lon,
    )

    genera: dict[str, int] = {}
    sources: dict[str, int] = {}
    doc = {
        "city": city, "run": manifest["run"], "tileM": tile_m,
        "dedupCellM": round(cell_lat * 111320.0, 3),
        "boundary": manifest.get("boundary"),
        "tiles": tiles,
        # Column arrays: tens of thousands of points stay a few MB.
        "predictions": {"tile": [], "lon": [], "lat": [], "score": [], "genus": [], "absorbed": []},
        "genera": [],
        "trees": {"lon": [], "lat": [], "source": []},
        "sources": [],
    }
    cols = doc["predictions"]
    for (k, p), absorbed in zip(detections, flags):
        genus = p.get("genus") or ""
        cols["tile"].append(k)
        cols["lon"].append(round(p["longitude"], 6))
        cols["lat"].append(round(p["latitude"], 6))
        cols["score"].append(round(float(p["centerConfidence"]), 3))
        cols["genus"].append(genera.setdefault(genus, len(genera)))
        cols["absorbed"].append(1 if absorbed else 0)
    for lat, lon, source in published:
        doc["trees"]["lon"].append(round(lon, 6))
        doc["trees"]["lat"].append(round(lat, 6))
        doc["trees"]["source"].append(sources.setdefault(source, len(sources)))
    doc["genera"] = list(genera)
    doc["sources"] = list(sources)
    target = out / "overview.json"
    target.write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")
    done = sum(t["status"] == "ok" for t in tiles)
    print(f"{city}: {done}/{len(tiles)} tiles predicted, {len(detections)} detections "
          f"({sum(flags)} absorbed by a published tree), {len(published)} published trees -> {target}",
          file=sys.stderr)
    return 0


DEFAULT_REMOTE = "gs://arborary-world-curation-archive/bulk"
# A gcloud rsync hung for three days on Windows and froze the batch loop with it.
GCLOUD_TIMEOUT_SECONDS = 900
# gcloud is a .cmd file on Windows, whose command line stops at 8,191 characters.
GCLOUD_FILES = 25


def _gcloud(*args: str) -> None:
    command = ["gcloud.cmd" if os.name == "nt" else "gcloud", "storage", *args]
    print("$ " + " ".join(command), file=sys.stderr)
    subprocess.run(command, check=True, timeout=GCLOUD_TIMEOUT_SECONDS)


def _sync_or_warn(args: argparse.Namespace, direction: str) -> None:
    """Sync around a predict batch; a failed sync is not a failed batch, since the
    tiles are on disk and the next batch's push sends them."""
    try:
        sync(argparse.Namespace(out=args.out, remote=args.remote, direction=direction))
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        print(f"WARNING: sync {direction} failed, continuing: {error}", file=sys.stderr)


def run_bundle_files(artifacts: Path, run: str) -> list[str]:
    """Paths, relative to *artifacts*, that point_predict.Predictor loads for *run*."""
    run_dir = artifacts / "runs" / run
    files = [f"runs/{run}/{p.name}" for p in sorted(run_dir.iterdir())
             if p.is_file() and (p.suffix == ".json" or p.name == "COMPLETE")]
    checkpoints, datasets = set(), set()
    from tree_predictions.point_predict import own_cohorts

    for metadata_path in own_cohorts(run_dir):
        cohort = metadata_path.parent.name
        files += [f"runs/{run}/evaluation/{cohort}/evaluation-metadata.json",
                  f"runs/{run}/evaluation/{cohort}/taxonomy.json"]
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        checkpoints.add(Path(str(metadata["checkpoint"])).name)
        datasets.add(metadata["config"]["dataset"])
    files += [f"runs/{run}/checkpoints/{name}" for name in sorted(checkpoints)]
    files += [f"chips/{dataset}/normalization.json" for dataset in sorted(datasets)]
    return files


def run_bundle(args: argparse.Namespace) -> int:
    artifacts = Path(args.artifacts)
    remote = f"{args.remote.rstrip('/')}/runs/{args.run}"
    if args.direction == "push":
        for rel in run_bundle_files(artifacts, args.run):
            _gcloud("cp", "--no-clobber", str(artifacts / rel), f"{remote}/{rel}")
    else:
        # Mirror the remote tree into artifacts/; files already here are kept.
        _gcloud("rsync", "--recursive", "--no-clobber", f"{remote}/runs", str(artifacts / "runs"))
        _gcloud("rsync", "--recursive", "--no-clobber", f"{remote}/chips", str(artifacts / "chips"))
    return 0


def sync(args: argparse.Namespace) -> int:
    out = Path(args.out)
    remote = f"{args.remote.rstrip('/')}/{out.name}"
    (out / "tiles").mkdir(parents=True, exist_ok=True)
    # Parts are never rewritten and their names order them, so the union of two
    # machines' is right.  -u is for the JSON records of older runs: a tile
    # retried on one machine is not overwritten by the other's error record.
    if args.direction in ("pull", "both"):
        _gcloud("rsync", "-u", f"{remote}/tiles", str(out / "tiles"))
        _gcloud("rsync", "-u", "--exclude", r"^(?!plan\.json$).*", remote, str(out))
    if args.direction in ("push", "both"):
        _gcloud("rsync", "-u", str(out / "tiles"), f"{remote}/tiles")
        _gcloud("cp", str(out / "plan.json"), f"{remote}/plan.json")
    return 0


DEFAULT_STAGING = "gs://trilogy_job_data_us_east1/duckdb/staging"
DEFAULT_REVIEWER = "http://127.0.0.1:4174"


def freeze_confirmed(reviewer: str) -> dict[str, Any]:
    """Freeze every confirmed prediction through the local reviewer; its summary."""
    request = urllib.request.Request(
        f"{reviewer.rstrip('/')}/api/satellite/freeze-confirmed", data=b"{}", method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.load(response)


def world_tiles(latitudes, longitudes):
    """The z11 world tile of each position, as names `z11_{x}_{y}`."""
    import numpy as np

    n = 1 << WORLD_TILE_ZOOM
    lat = np.radians(np.clip(np.asarray(latitudes, dtype=float), -_MERCATOR_MAX_LAT, _MERCATOR_MAX_LAT))
    x = np.clip(np.floor((np.asarray(longitudes, dtype=float) + 180.0) / 360.0 * n), 0, n - 1).astype(np.int64)
    y = np.clip(np.floor((1.0 - np.arcsinh(np.tan(lat)) / np.pi) / 2.0 * n), 0, n - 1).astype(np.int64)
    codes, place = np.unique(x * n + y, return_inverse=True)
    return np.array([f"z{WORLD_TILE_ZOOM}_{c // n}_{c % n}" for c in codes.tolist()], dtype=str)[place]


def run_coverage(out: Path) -> dict[str, Any]:
    """What assemble recorded of the ground this run covered (coverage.json):
    the plan tiles it predicted, in the plan's grid."""
    path = out / "coverage.json"
    if not path.exists():
        raise SystemExit(f"no {path}: assemble this run again (it records the ground upload replaces)")
    coverage = json.loads(path.read_text(encoding="utf-8"))
    coverage["tiles"] = {tuple(t) for t in coverage["tiles"]}
    return coverage


def covered_world_tiles(covered: set[tuple[int, int]], epsg: int, tile_m: float) -> set[str]:
    """Every world tile a corner of a covered plan tile falls in."""
    import numpy as np
    from pyproj import Transformer

    if not covered:
        return set()
    back = Transformer.from_crs(f"EPSG:{epsg}", "EPSG:4326", always_xy=True)
    i = np.array([t[0] for t in covered], dtype=float)
    j = np.array([t[1] for t in covered], dtype=float)
    names: set[str] = set()
    for di in (0, 1):
        for dj in (0, 1):
            lon, lat = back.transform((i + di) * tile_m, (j + dj) * tile_m)
            names.update(world_tiles(lat, lon).tolist())
    return names


def in_coverage(table, covered: set[tuple[int, int]], epsg: int, tile_m: float):
    """A mask of *table*'s rows inside the covered plan tiles."""
    import numpy as np
    from pyproj import Transformer

    forward = Transformer.from_crs("EPSG:4326", f"EPSG:{epsg}", always_xy=True)
    xs, ys = forward.transform(table.column("longitude").to_numpy(), table.column("latitude").to_numpy())
    codes = tile_codes(np.floor(np.asarray(xs) / tile_m), np.floor(np.asarray(ys) / tile_m))
    return np.isin(codes, tile_codes(*zip(*covered)) if covered else np.array([], dtype=np.int64))


def published_tile(name: str, work: Path):
    """The tile's published staged rows, or an empty table."""
    import pyarrow.parquet as pq

    path = work / f"{name}.base.parquet"
    try:
        fetch_base(TILE_STAGING_URL.format(tile=name), path)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return staged_table([])
        raise
    return conform_staged(pq.read_table(path))


def stage_world_tiles(staged, coverage: dict[str, Any], masks: list[dict[str, Any]], work: Path,
                      base=published_tile) -> dict[str, dict[str, int]]:
    """Write the run *staged* into the world tiles it touches, under *work*: each
    tile is its published rows with those on the run's covered ground replaced
    by the run's (patch_onto, which also settles the seam), masked. Returns the
    counts by tile."""
    import numpy as np
    import pyarrow as pa

    covered, epsg, tile_m = coverage["tiles"], int(coverage["epsg"]), float(coverage["tileM"])
    staged = conform_staged(staged)
    # Only the run's own rows: an older run's rows patched into the file
    # stay wherever the published tile already has them.
    run = staged.filter(pa.array(in_coverage(staged, covered, epsg, tile_m)))
    names = world_tiles(run.column("latitude").to_numpy(), run.column("longitude").to_numpy())
    touched = set(names.tolist()) | covered_world_tiles(covered, epsg, tile_m)
    work.mkdir(parents=True, exist_ok=True)
    ground = covered_codes(covered)
    counts: dict[str, dict[str, int]] = {}
    for name in sorted(touched):
        published = base(name, work)
        table, stats = patch_onto(published, run.filter(pa.array(names == name)), ground, epsg, tile_m, float(coverage.get("seamRadiusM", 2.0)))
        rows = write_masked(table, work / f"{name}_predicted_staging.parquet", masks, work)
        counts[name] = {"published": stats["base"], "replaced": stats["replaced"], "new": stats["new"], "rows": rows}
    return counts


def upload(args: argparse.Namespace) -> int:
    import pyarrow.parquet as pq

    out = Path(args.out)
    city = args.city or json.loads((out / "plan.json").read_text(encoding="utf-8"))["city"]
    staged = out / f"{city.lower()}_predicted_staging.parquet"
    if not staged.exists():
        print(f"no {staged}; run assemble first", file=sys.stderr)
        return 1
    inventory = out / INVENTORY_NAME
    coverage_path = out / "coverage.json"
    # Written again whenever assemble ran since: it inventories the ground assemble covered.
    if not inventory.exists() or (coverage_path.exists()
                                  and coverage_path.stat().st_mtime > inventory.stat().st_mtime):
        write_inventory(out)
    coverage = run_coverage(out)
    work = out / "world-tiles"
    counts = stage_world_tiles(pq.read_table(staged), coverage, load_masks(args.masks), work)
    (out / "world-tiles.json").write_text(json.dumps(counts, indent=1) + "\n", encoding="utf-8")
    print(f"{city}: {sum(c['new'] for c in counts.values()):,} run rows into {len(counts)} world tiles, "
          f"{sum(c['replaced'] for c in counts.values()):,} published rows replaced -> {work}", file=sys.stderr)
    if args.dry_run:
        return 0
    if args.no_freeze:
        print("WARNING: not freezing confirmed predictions; check-ins on this city's "
              "predicted trees lose their tree when the new file is read", file=sys.stderr)
    else:
        try:
            result = freeze_confirmed(args.reviewer)
        except (urllib.error.URLError, OSError) as error:
            print(f"refusing to upload: could not freeze confirmed predictions through {args.reviewer} "
                  f"({error}). Start the reviewer (cd reviewer && pnpm start), or pass --no-freeze.",
                  file=sys.stderr)
            return 1
        print(f"froze {result.get('frozenNow', 0)} confirmed predictions, "
              f"{result.get('coveredNow', 0)} already covered by a satellite tree, "
              f"{result.get('alreadyFrozen', 0)} frozen before", file=sys.stderr)
        for skipped in result.get("skipped", []):
            print(f"WARNING: not frozen: {skipped.get('predictedTreeId')}: {skipped.get('reason')}", file=sys.stderr)
    # The inventory first: a staged row is never published without the scenes it was read from.
    _gcloud("cp", str(inventory), f"{args.staging.rstrip('/')}/{inventory_object_name(out)}")
    files = [str(work / f"{name}_predicted_staging.parquet") for name in sorted(counts)]
    for k in range(0, len(files), GCLOUD_FILES):
        _gcloud("cp", *files[k:k + GCLOUD_FILES], f"{args.staging.rstrip('/')}/")
    return 0


def inventory(args: argparse.Namespace) -> int:
    """Write the run's imagery inventory, and with --upload publish it alone
    (a run uploaded before inventories existed)."""
    out = Path(args.out)
    target = write_inventory(out, recover=args.recover, allow_missing=args.allow_missing,
                             cache_root=Path(args.artifacts) / "point-tiles")
    if args.upload:
        _gcloud("cp", str(target), f"{args.staging.rstrip('/')}/{inventory_object_name(out)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--artifacts", default="artifacts", help="artifacts root (default: ./artifacts)")
    sub = parser.add_subparsers(dest="step", required=True)

    p = sub.add_parser("plan", help="choose the city's tiles")
    p.add_argument("--city", required=True)
    model = p.add_mutually_exclusive_group(required=True)
    model.add_argument("--release", help="installed immutable release ID")
    model.add_argument("--run", help="training run id or installed release ID")
    p.add_argument("--rings", type=int, default=1, help="tiles of margin around the published trees (default 1)")
    p.add_argument("--boundary", default=None, help="GeoJSON polygon(s); keep only tiles centred inside")
    p.add_argument("--fill", action="store_true", help="plan every tile inside --boundary, not only those near published trees")
    p.add_argument("--imagery", default=None, metavar="CATALOG",
                   help="a local imagery catalog (JSON) to read instead of NAIP; its CRS is the plan's grid")
    p.add_argument("--skip-plan", action="append", default=None, metavar="PLAN",
                   help="leave out the tiles of this earlier plan.json (repeatable): fill only the gaps")
    p.add_argument("--out", required=True)
    p.add_argument("--margin", type=int, default=DEFAULT_MARGIN_PX, metavar="PX",
                   help=f"pixels each context window discards at its edges (default {DEFAULT_MARGIN_PX}: "
                        "16 windows for every 3 x 3 tiles; 128 is four windows a tile)")

    p = sub.add_parser("predict", help="predict planned tiles within a time budget; rerun to continue")
    p.add_argument("--out", required=True)
    p.add_argument("--profile", action="store_true",
                   help="print a JSON timing and GPU budget summary to stderr after prediction")
    p.add_argument("--max-minutes", type=float, default=15.0)
    p.add_argument("--limit", type=int, default=None, help="at most this many tiles this batch")
    p.add_argument("--near", default=None, metavar="LAT,LON", help="predict the tiles nearest this point first")
    p.add_argument("--sync", action="store_true", help="sync with --remote before and after the batch")
    p.add_argument("--remote", default=DEFAULT_REMOTE)
    p.add_argument("--min-score", type=float, default=0.1, help="keep candidates scoring at least this (default 0.1)")
    p.add_argument("--year", type=int, default=None)
    p.add_argument("--device", default="auto",
                   help="auto (CUDA, else CPU), a torch device, or dml / dml:N for an AMD or Intel GPU on Windows")
    p.add_argument("--retry-errors", action="store_true")
    p.add_argument("--refresh-imagery", action="store_true",
                   help="also rerun legacy records against coverage-v3 imagery; resumable, no publication")
    p.add_argument("--tile-list", default=None,
                   help="restrict to a JSON array of plan record stems (i_j); combine with --refresh-imagery")
    p.add_argument("--no-context", action="store_true", help="predict each tile alone (edge artefacts; 1/4 the passes)")
    p.add_argument("--shard", type=parse_shard, default=None, metavar="K/N",
                   help="predict only the K-th of N disjoint sets of tiles; run one process per K on one machine")
    p.add_argument("--threads", type=int, default=None, help="CPU threads for the model (default: torch's)")
    p.add_argument("--prefetch", type=int, default=4, metavar="N",
                   help="blocks whose imagery is read ahead while the model runs (default 4; 0 reads each "
                        "block only when it is predicted)")
    p.add_argument("--swin-attention", type=Path, metavar="DIR",
                   help="use the trusted native/swin build in DIR on DirectML "
                        "(four-band Swin-Small checkpoints, implies --sparse-classification)")
    p.add_argument("--swin-native-blocks", action="store_true",
                   help="run all 24 Swin blocks as FP32 shaders (requires --swin-attention DIR, "
                        "implies --swin-mlp and --swin-grid-attention)")
    p.add_argument("--swin-batch-size", type=int, choices=(1, 2, 4),
                   help="windows per native block dispatch (default 4). Smaller batches "
                        "reduce memory use and can change FP32 rounding.")
    p.add_argument("--swin-grid-attention", action="store_true",
                   help="skip padded Swin projections (requires --swin-attention DIR, "
                        "can be combined with --swin-mlp)")
    p.add_argument("--swin-mlp", action="store_true",
                   help="also fuse the FP32 feed-forward layers (requires --swin-attention DIR)")
    p.add_argument("--sparse-classification", action="store_true",
                   help="experimental DirectML size and taxon prediction at candidate peaks "
                        "(run checkpoints, 512 px chips and 64 px margins)")
    p.add_argument("--workers", type=int, default=None, metavar="N",
                   help="blocks predicted side by side, taking turns on the GPU (default 3 with --device dml, "
                        "else 1; needs --prefetch)")

    p = sub.add_parser("assemble", help="threshold, seam dedup and write the staged parquet")
    p.add_argument("--out", required=True)
    p.add_argument("--threshold", type=float, required=True, help="publish detections scoring at least this")
    p.add_argument("--seam-radius-m", type=float, default=2.0)
    p.add_argument("--city", default=None)
    p.add_argument("--from-bundles", default=None, help="assemble reviewer tile bundles under this directory instead")
    p.add_argument("--habits", default=ENRICHMENT_URL,
                   help="enrichment parquet the leaf habits are read from ('none' writes no habit)")
    p.add_argument("--habit-share", type=float, default=DEFAULT_HABIT_SHARE,
                   help="call a leaf habit when it holds at least this share of the top species "
                        "candidates' probability")
    p.add_argument("--masks", default=str(MASKS_DIR), metavar="DIR",
                   help="drop rows inside the mask polygons under DIR ('none' for no masks; "
                        "default: imagery_model/prediction_masks)")

    p = sub.add_parser("mask", help="apply the masks to a staged file as it is (a mask added after publishing)")
    p.add_argument("--out", required=True)
    p.add_argument("--city", required=True)
    p.add_argument("--staged", required=True, metavar="BASE",
                   help="the staged parquet to mask: a path or a URL (a published tile's, to re-mask it)")
    p.add_argument("--masks", default=str(MASKS_DIR), metavar="DIR")

    p = sub.add_parser("retile", help="rewrite a staged file with one row group per map tile")
    p.add_argument("--city", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--staged", required=True, metavar="PARQUET",
                   help="the staged file: a path or a URL")

    p = sub.add_parser("remint", help="rewrite a staged file with every id in the current format")
    p.add_argument("--out", required=True)
    p.add_argument("--city", required=True)
    p.add_argument("--staged", required=True, metavar="BASE",
                   help="the staged parquet to rewrite: a path or a URL")
    p.add_argument("--masks", default=str(MASKS_DIR), metavar="DIR")

    p = sub.add_parser("inventory", help="write the run's imagery inventory (upload writes it when missing)")
    p.add_argument("--out", required=True)
    p.add_argument("--recover", action="store_true",
                   help="find the scenes of tiles recorded before inventories, from the window cache or the catalog")
    p.add_argument("--allow-missing", action="store_true", help="write the versions found, leave out the rest")
    p.add_argument("--upload", action="store_true", help="publish the inventory to --staging")
    p.add_argument("--staging", default=DEFAULT_STAGING)

    p = sub.add_parser("overview", help="write overview.json for the reviewer's map")
    p.add_argument("--out", required=True)

    p = sub.add_parser("compact", help="rewrite a run's per-tile JSON records as parquet parts")
    p.add_argument("--out", required=True)
    p.add_argument("--delete", action="store_true",
                   help="delete each JSON file once its part is written and checked (the parts round the values)")

    p = sub.add_parser("sync", help="merge plan.json and tiles/ with the remote copy")
    p.add_argument("--out", required=True)
    p.add_argument("--remote", default=DEFAULT_REMOTE)
    p.add_argument("direction", nargs="?", choices=["both", "pull", "push"], default="both")

    p = sub.add_parser("run-bundle", help="push or pull the files predict needs for a run")
    p.add_argument("direction", choices=["push", "pull"])
    p.add_argument("--run", required=True)
    p.add_argument("--remote", default=DEFAULT_REMOTE)

    p = sub.add_parser("upload", help="freeze confirmed predictions, then stage the run into its world tiles")
    p.add_argument("--out", required=True)
    p.add_argument("--city", default=None, help="default: the plan's city")
    p.add_argument("--staging", default=DEFAULT_STAGING)
    p.add_argument("--reviewer", default=DEFAULT_REVIEWER, help=f"the local reviewer (default {DEFAULT_REVIEWER})")
    p.add_argument("--no-freeze", action="store_true", help="upload without freezing confirmed predictions")
    p.add_argument("--dry-run", action="store_true", help="write the tile files under <out>/world-tiles and stop")
    p.add_argument("--masks", default=str(MASKS_DIR), metavar="DIR")

    args = parser.parse_args(argv)
    disable_power_throttling()
    return {
        "plan": plan, "predict": predict, "assemble": assemble, "mask": mask, "remint": remint, "retile": retile,
        "overview": overview, "inventory": inventory, "compact": compact,
        "sync": sync, "run-bundle": run_bundle, "upload": upload,
    }[args.step](args)


if __name__ == "__main__":
    raise SystemExit(main())

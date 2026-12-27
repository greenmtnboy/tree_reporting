"""National registers, read from the portal once and by every city from a copy.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

A national register (the US National Register, the Dutch rijksmonumenten,
Luxembourg's protected buildings, ...) used to be read live by every city it
covers: hundreds of jobs a week asking one server for one rectangle each.
That is a poor way to treat a public service, and it made one server's outage
hundreds of failed jobs (December 2026: 231 on the National Park Service, 191
on Luxembourg's geoportal).

So each register is **staged**: one `register-{name}` job reads it whole and
publishes `staging/{name}_register_staging.parquet`
(`data/register_staging/`), and the cities read only that object.  A portal
that is down costs its one job a tick, and the cities keep building from the
last copy.

* **The copy is the portal's own features**, geometry and properties as JSON
  in the portal's dialect (Esri or GeoJSON), so a city's mapping code is what
  it was when it read the portal.  One row per feature, in the portal's order.
* **`edited_at` is what a city's freshness probe reads.**  Where the register
  dates its rows it is the row's own stamp, so an edit in Texas does not
  rebuild a town in Ohio; where it dates only the whole file, every row
  carries that.
* **The box test is on the feature's envelope**, which can admit a polygon
  the portal's own intersection would not.  Every reader narrows further, by
  the city's line or the register's own place name.

When five cities or more read one register, stage it: `docs/LANDMARKS.md`
("Shared registers").  `tests/test_registers.py` holds that no city reads a
staged register's portal.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from shared.boundary import RangedFile
from shared.ingest import UpstreamUnavailable, staging_modified_at, staging_url

# (lat_min, lat_max, lon_min, lon_max), the order CITY_BOUNDS uses.
Box = tuple[float, float, float, float]

SCHEMA = pa.schema(
    [
        ("feature_key", pa.string()),
        ("layer", pa.string()),
        ("position", pa.int64()),
        ("west", pa.float64()),
        ("south", pa.float64()),
        ("east", pa.float64()),
        ("north", pa.float64()),
        ("edited_at", pa.timestamp("us")),  # UTC
        ("feature", pa.string()),
    ]
)

CHUNK_ROWS = 5_000
_EPOCH = datetime.fromtimestamp(0, tz=timezone.utc)


def object_name(register: str) -> str:
    return f"{register}_register_staging.parquet"


# ---------------------------------------------------------------------------
# Writing: the register job
# ---------------------------------------------------------------------------


def _points(coordinates) -> Iterator[tuple[float, float]]:
    if not coordinates:
        return
    if isinstance(coordinates[0], (int, float)):
        yield coordinates[0], coordinates[1]
        return
    for part in coordinates:
        yield from _points(part)


def envelope(geometry: dict | None) -> tuple[float | None, float | None, float | None, float | None]:
    """(west, south, east, north) of an Esri or GeoJSON geometry, Nones without one."""
    if not geometry:
        return None, None, None, None
    if "x" in geometry:
        points = [(geometry["x"], geometry.get("y"))]
    else:
        points = list(_points(geometry.get("rings") or geometry.get("coordinates")))
    try:
        # An ArcGIS server writes a missing point as the string "NaN".
        points = [(float(x), float(y)) for x, y in points]
    except (TypeError, ValueError):
        return None, None, None, None
    if not points or any(x != x or y != y for x, y in points):
        return None, None, None, None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _naive_utc(stamp: datetime | None) -> datetime | None:
    return stamp.astimezone(timezone.utc).replace(tzinfo=None) if stamp else None


def register_table(
    layers: Iterable[tuple[str, Iterable[dict]]],
    edited_at: Callable[[dict], datetime | None],
) -> pa.Table:
    """The rows a register job publishes, from (layer, its features) pairs.

    A layer with no features raises: a register does not empty itself, so that
    is a query that broke, and publishing it would blank every city it covers.
    """
    batches: list[pa.RecordBatch] = []
    rows: list[dict] = []

    def flush() -> None:
        if rows:
            batches.append(pa.RecordBatch.from_pylist(rows, schema=SCHEMA))
            rows.clear()

    for layer, features in layers:
        position = 0
        for feature in features:
            west, south, east, north = envelope(feature.get("geometry"))
            rows.append(
                {
                    "feature_key": f"{layer}#{position}",
                    "layer": layer,
                    "position": position,
                    "west": west,
                    "south": south,
                    "east": east,
                    "north": north,
                    "edited_at": _naive_utc(edited_at(feature)),
                    "feature": json.dumps(feature, ensure_ascii=False, separators=(",", ":")),
                }
            )
            position += 1
            if len(rows) >= CHUNK_ROWS:
                flush()
        if not position:
            raise RuntimeError(f"register layer {layer} returned no features")
    flush()
    return pa.Table.from_batches(batches, schema=SCHEMA)


# ---------------------------------------------------------------------------
# Reading: the cities
# ---------------------------------------------------------------------------


@lru_cache(maxsize=None)
def _staged_file(register: str) -> pq.ParquetFile:
    """The staged register, opened: its footer read, its columns fetched as asked."""
    name = object_name(register)
    if staging_modified_at(name) == _EPOCH:
        # Availability, not a bug here: a probe degrades and the city keeps
        # its published parquet until the register job has run.
        raise UpstreamUnavailable(f"{name} is not staged yet; run the register-{register} job")
    try:
        # The objects are served with max-age=3600; see `staging_modified_at`.
        return pq.ParquetFile(RangedFile(f"{staging_url(name)}?cb={int(time.time())}"))
    except OSError as err:
        raise UpstreamUnavailable(f"cannot read {name}: {err}") from err


@lru_cache(maxsize=None)
def _column(register: str, name: str) -> pa.ChunkedArray:
    """One column of the register.  A probe never fetches `feature`, which is
    nearly all of the object."""
    parquet = _staged_file(register)
    try:
        return parquet.read(columns=[name])[name]
    except OSError as err:
        raise UpstreamUnavailable(f"cannot read {object_name(register)}: {err}") from err


def _mask(register: str, layer: str | None, box: Box | None):
    mask = pc.is_valid(_column(register, "layer"))
    if layer is not None:
        mask = pc.equal(_column(register, "layer"), layer)
        if not pc.any(mask).as_py():
            raise RuntimeError(f"the staged {register} register has no layer {layer!r}")
    if box is not None:
        lat_min, lat_max, lon_min, lon_max = box
        for name, test, bound in (
            ("west", pc.less_equal, lon_max),
            ("east", pc.greater_equal, lon_min),
            ("south", pc.less_equal, lat_max),
            ("north", pc.greater_equal, lat_min),
        ):
            # A feature with no geometry is outside every box.
            mask = pc.and_(mask, pc.fill_null(test(_column(register, name), bound), False))
    return mask


def staged_features(
    register: str, layer: str, box: Box | None = None, *, containing: str | None = None
) -> list[dict]:
    """The layer's features whose envelope meets *box*, in the portal's order.

    *containing* keeps the features whose JSON holds that text, before any is
    decoded: a cheap first cut for a caller that then tests the property."""
    mask = _mask(register, layer, box)
    texts = _column(register, "feature").filter(mask)
    positions = _column(register, "position").filter(mask)
    if containing is not None:
        held = pc.match_substring(texts, containing)
        texts, positions = texts.filter(held), positions.filter(held)
    return [json.loads(text) for text in texts.take(pc.sort_indices(positions)).to_pylist()]


def register_edited_at(register: str, box: Box | None = None, *, layer: str | None = None) -> datetime | None:
    """The newest `edited_at` in *box*, or None when no dated feature is there."""
    stamp = pc.max(_column(register, "edited_at").filter(_mask(register, layer, box))).as_py()
    return stamp.replace(tzinfo=timezone.utc) if stamp else None


def register_updated_at(register: str, *, layer: str | None = None) -> datetime:
    """The newest `edited_at` in the whole register, or in one layer of it."""
    stamp = register_edited_at(register, layer=layer)
    if stamp is None:
        raise RuntimeError(f"the staged {register} register dates none of its features")
    return stamp


# ---------------------------------------------------------------------------
# An ArcGIS layer that is staged
# ---------------------------------------------------------------------------

_EQUALS = re.compile(r"\s*(\w+)\s*=\s*'((?:[^']|'')*)'\s*")


@dataclass(frozen=True)
class StagedLayer:
    """A staged ArcGIS layer, for `shared.platforms.arcgis.iter_features`.

    A city reads it as it read the server: the same fields, an envelope in
    `extra_params`, and a `where` of `FIELD = 'value'` terms joined by AND.
    Anything else raises rather than answering more than was asked for."""

    register: str
    layer: str

    def features(self, *, out_fields: str, where: str, out_sr: int | str, extra_params: dict | None) -> list[dict]:
        if str(out_sr) != "4326":
            raise ValueError(f"the staged {self.register} register is in WGS84, not {out_sr}")
        found = staged_features(self.register, self.layer, self._box(extra_params or {}))
        if out_fields != "*" and found:
            missing = {f.strip() for f in out_fields.split(",")} - set(found[0].get("attributes") or {})
            if missing:
                raise RuntimeError(f"the staged {self.register} register does not carry {sorted(missing)}")
        for field, value in self._terms(where):
            # The server's collation ignores case.
            found = [
                f for f in found
                if str((f.get("attributes") or {}).get(field) or "").strip().lower() == value.lower()
            ]
        return found

    @staticmethod
    def _box(params: dict) -> Box | None:
        if not params:
            return None
        expected = {"geometryType": "esriGeometryEnvelope", "inSR": "4326", "spatialRel": "esriSpatialRelIntersects"}
        if set(params) - set(expected) != {"geometry"} or any(
            str(params.get(k, v)) != v for k, v in expected.items()
        ):
            raise ValueError(f"a staged layer is read by a WGS84 envelope, not {params}")
        west, south, east, north = (float(part) for part in params["geometry"].split(","))
        return south, north, west, east

    @staticmethod
    def _terms(where: str) -> list[tuple[str, str]]:
        if where.strip() == "1=1":
            return []
        terms = [_EQUALS.fullmatch(term) for term in re.split(r"\bAND\b", where)]
        if not all(terms):
            raise ValueError(f"a staged layer cannot evaluate {where!r}")
        return [(m.group(1), m.group(2).replace("''", "'")) for m in terms]

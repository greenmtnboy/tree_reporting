"""LIDAR segments grown from raw point clouds, for the LIDAR segment import
(shared/canopy.py).

NOT a uv inline script -- an importable module, like `shared.canopy`.

Two surveys publish points rather than segments: AHN5 over Amsterdam and the
District of Columbia's 2024 flight.  Their segments -- one per crown the
segmentation finds -- are grown here, in two
stages, so a job never holds more than one tile of points and a crown on a
tile's edge is grown whole:

1. **Canopy height, per tile** (`lidar-chm-{survey}-{batch}` jobs, `tile_chm`):
   a tile's classified points become a 0.5 m canopy height model (CHM) on a
   grid fixed in the survey's CRS -- the lowest ground return per cell, gaps
   filled coarse-to-fine; the highest vegetation return per cell, closed with
   a 3x3 maximum so a leaf-off crown's sparse branches read as one crown; their
   difference.  Only cells at least HEIGHT_MIN_M tall are kept.  The grid is
   global, so neighbouring tiles' cells meet exactly; each batch of tiles is
   one parquet (`staging/lidar/{survey}_chm_{batch}.parquet`).
2. **Segments, per window** (the `lidar-segments-{code}` job, `window_segments`): 1 km
   windows of the joined CHM plus a 20 m margin.  Treetops are local maxima
   of the lightly smoothed CHM, with a search radius that grows with height,
   thinned so no two are closer than the taller one's radius; each top's
   crown is grown outwards over the cells still at least CROWN_FLOOR of its
   height, never past RADIUS_MAX_M, every top growing a ring at a time so a
   cell between two crowns goes to the nearer.  A crown smaller than
   AREA_MIN_M2 is a pole or a sign and is dropped.  A window keeps the crowns
   whose top is inside it, so every crown is grown once.

A segment is a circle at its treetop: the 99th percentile of its cells' height,
and the radius of a circle of its area.  That is the LIDAR segment import's shape
(SEGMENT_SCHEMA), the same as a published segment layer's.
"""

from __future__ import annotations

import json
import math
import sys
import warnings
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from shared.canopy import PointCloudSurvey, chm_staging_name

if TYPE_CHECKING:
    import pyarrow as pa

CELL_M = 0.5
HEIGHT_MIN_M = 2.0
HEIGHT_MAX_M = 60.0
# A crown stops where the canopy falls below this share of its top: the
# understorey and the gap between two crowns belong to neither.
CROWN_FLOOR = 0.4
AREA_MIN_M2 = 3.0
RADIUS_MAX_M = 15.0
# Treetop search radius in metres: 1 m for a 2 m shrub, 4 m past 50 m.
TOP_RADIUS_BASE_M = 1.0
TOP_RADIUS_PER_M = 0.06
TOP_RADIUS_MAX_M = 4.0
WINDOW_M = 1000.0
MARGIN_M = 20.0
# A vegetation return flown outside the survey's year is fill from another
# flight (DC's tiles carry 2022 ground and building points); past this share
# the tile belongs to another survey and is refused.
OTHER_YEAR_MAX = 0.01
# A tile the index lists that the server does not have (open water at the
# survey's edge) is skipped; past this share of a batch, the index is wrong.
MISSING_TILES_MAX = 0.05

GPS_EPOCH = datetime(1980, 1, 6, tzinfo=timezone.utc)
USER_AGENT = "urban-tree-reporting (+https://github.com/greenmtnboy/tree_reporting)"


@dataclass(frozen=True)
class Tile:
    name: str
    url: str
    # The part of the tile whose cells it publishes, in the survey's CRS; None
    # for all of it.  AHN sub-tiles overlap their neighbours by 20 m.
    core: tuple[float, float, float, float] | None
    centre: tuple[float, float]


# ---------------------------------------------------------------------------
# Tiles
# ---------------------------------------------------------------------------

AHN_SHEET_W, AHN_SHEET_H = 5000.0, 6250.0
AHN_SUB_W, AHN_SUB_H = 1000.0, 1250.0
AHN5_BASE = "https://geotiles.citg.tudelft.nl/AHN5_T/"


@cache
def ahn_sheets() -> dict[str, str]:
    """AHN kaartblad names by GeoTiles grid `"col,row"`, as geotiles.nl's own
    tile map lists them: a sheet covers x 5000*col - 100000 + [0, 5000) and
    y 6250*row + 200000 + [0, 6250) in RD New."""
    return json.loads(Path(__file__).with_name("ahn_sheets.json").read_text("utf-8"))


def ahn_subtile(x: float, y: float) -> tuple[str, tuple[float, float, float, float]] | None:
    """The GeoTiles sub-tile (`25GN1_01`) holding an RD point, and its core.
    Sub-tiles are numbered 01-25 row by row from the sheet's north-west."""
    col = math.floor((x + 100000) / AHN_SHEET_W)
    row = math.floor((y - 200000) / AHN_SHEET_H)
    sheet = ahn_sheets().get(f"{col},{row}")
    if sheet is None:
        return None
    x0 = col * AHN_SHEET_W - 100000
    top = row * AHN_SHEET_H + 200000 + AHN_SHEET_H
    c = min(4, math.floor((x - x0) / AHN_SUB_W))
    r = min(4, math.floor((top - y) / AHN_SUB_H))
    left, upper = x0 + c * AHN_SUB_W, top - r * AHN_SUB_H
    return f"{sheet}_{r * 5 + c + 1:02d}", (left, upper - AHN_SUB_H, left + AHN_SUB_W, upper)


def ahn_tiles_within(city_code: str, buffer_m: float) -> list[Tile]:
    """Every AHN5 sub-tile within *buffer_m* of a city's boundary."""
    from pyproj import Transformer
    from shapely import Polygon, box, unary_union
    from shapely.ops import transform

    from shared.boundary import city_boundary

    boundary = city_boundary(city_code)
    if boundary is None:
        raise ValueError(f"{city_code} has no boundary to buffer")
    to_rd = Transformer.from_crs("EPSG:4326", "EPSG:28992", always_xy=True).transform
    # Buffered, a hole in the boundary is filled anyway: the union of its rings.
    outline = unary_union([Polygon(ring) for ring in boundary.rings])
    area = transform(to_rd, outline).buffer(buffer_m)
    x0, y0, x1, y1 = area.bounds
    tiles = {}
    x = math.floor(x0 / AHN_SUB_W) * AHN_SUB_W
    while x < x1:
        y = math.floor(y0 / AHN_SUB_H) * AHN_SUB_H
        while y < y1:
            found = ahn_subtile(x + 1, y + 1)
            if found and area.intersects(box(*found[1])):
                name, core = found
                tiles[name] = Tile(name, AHN5_BASE + name + ".LAZ", core,
                                   ((core[0] + core[2]) / 2, (core[1] + core[3]) / 2))
            y += AHN_SUB_H
        x += AHN_SUB_W
    return sorted(tiles.values(), key=lambda t: t.name)


DC_LAS_2024 = "https://imagery.dcgis.dc.gov/dcgis/rest/services/Lidar/Classified_LAS_2024/ImageServer"


def dc_tiles() -> list[Tile]:
    """Every tile of the District's 2024 flight: its catalog's primary items,
    each one LAS file (`/download` names it, `/file` serves it)."""
    from urllib.parse import quote

    import requests

    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    found = session.get(DC_LAS_2024 + "/query", params=dict(
        where="Category=1", outFields="OBJECTID,Name", returnGeometry="true",
        outSR=2804, f="json"), timeout=120)
    found.raise_for_status()
    body = found.json()
    if "error" in body or body.get("exceededTransferLimit"):
        raise ValueError(f"DC LAS catalog: {body.get('error', 'incomplete page')}")
    tiles = []
    for feature in body["features"]:
        oid = feature["attributes"]["OBJECTID"]
        ring = feature["geometry"]["rings"][0]
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        listing = session.get(DC_LAS_2024 + "/download", params=dict(rasterIds=oid, f="json"), timeout=120)
        listing.raise_for_status()
        files = [f for f in listing.json().get("rasterFiles", []) if f["id"].lower().endswith(".las")]
        if len(files) != 1:
            raise ValueError(f"DC LAS catalog item {oid}: {len(files)} LAS files")
        name = files[0]["id"].replace("\\", "/").rsplit("/", 1)[-1][:-4]
        url = f"{DC_LAS_2024}/file?id={quote(files[0]['id'], safe='')}&rasterId={oid}"
        core = (min(xs), min(ys), max(xs), max(ys))
        tiles.append(Tile(name, url, core, ((core[0] + core[2]) / 2, (core[1] + core[3]) / 2)))
    return sorted(tiles, key=lambda t: t.name)


def survey_tiles(survey: PointCloudSurvey) -> list[Tile]:
    """Every tile of the survey's ground, from its tile index."""
    if survey.tile_index == "ahn5":
        return ahn_tiles_within(survey.owner, survey.buffer_m)
    if survey.tile_index == "dc_las_2024":
        return dc_tiles()
    raise ValueError(f"{survey.label}: unknown tile index {survey.tile_index!r}")


def batch_tiles(survey: PointCloudSurvey, batch: int, tiles: list[Tile] | None = None) -> list[Tile]:
    """Batch *batch* (0-based) of the survey's tiles: strips west to east, so
    a batch's tiles are neighbours and its seams are few."""
    if not 0 <= batch < survey.batches:
        raise ValueError(f"{survey.label} has batches 0-{survey.batches - 1}, not {batch}")
    ordered = sorted(tiles if tiles is not None else survey_tiles(survey), key=lambda t: (t.centre, t.name))
    size = math.ceil(len(ordered) / survey.batches)
    return ordered[batch * size:(batch + 1) * size]


def download(url: str, path: Path, attempts: int = 4,
             check: Callable[[Path], None] | None = None) -> Path:
    """Stream *url* to *path*, retrying a dropped connection; one at a time,
    as the project's client.  *check* refuses a file that arrived whole by
    the server's account but is not (a server that sends no Content-Length);
    what it raises is retried like a dropped connection."""
    import requests

    for attempt in range(attempts):
        try:
            with requests.get(url, stream=True, timeout=(30, 300), headers={"User-Agent": USER_AGENT}) as response:
                response.raise_for_status()
                expected = int(response.headers.get("Content-Length") or 0)
                with path.open("wb") as f:
                    for block in response.iter_content(1 << 22):
                        f.write(block)
            if expected and path.stat().st_size != expected:
                raise OSError(f"{url}: {path.stat().st_size} of {expected} bytes")
            if check is not None:
                try:
                    check(path)
                except ValueError as error:
                    raise OSError(f"{url}: {error}") from error
            return path
        except (OSError, requests.RequestException) as error:
            if attempt == attempts - 1:
                raise
            print(f"{url}: {error}; retrying", file=sys.stderr)
            time.sleep(10 * (attempt + 1))
    raise AssertionError("unreachable")


# ---------------------------------------------------------------------------
# Stage 1: a tile's canopy height model
# ---------------------------------------------------------------------------


def check_crs(wkt: str | None, expected: str, name: str, at: tuple[float, float]) -> None:
    """Refuse a tile whose header places a point elsewhere than *expected*
    does.  Positions, not EPSG codes: DC's WKT names NAD83(HARN) / Maryland
    without one."""
    from pyproj import CRS, Transformer

    if not wkt:
        raise ValueError(f"{name}: no CRS in the header")
    crs = CRS.from_wkt(wkt)
    horizontal = crs.sub_crs_list[0] if crs.is_compound else crs
    a = Transformer.from_crs(horizontal, "EPSG:4326", always_xy=True).transform(*at)
    b = Transformer.from_crs(expected, "EPSG:4326", always_xy=True).transform(*at)
    if abs(a[0] - b[0]) > 1e-5 or abs(a[1] - b[1]) > 1e-5:
        raise ValueError(f"{name}: expected {expected}, found {horizontal.name}")


def flight_year(gps: np.ndarray) -> np.ndarray:
    """The year of each adjusted (or plain) GPS standard time."""
    seconds = gps + np.where(gps < 1e9, 1e9, 0)
    days = (seconds // 86400).astype("int64")
    epoch = np.datetime64(GPS_EPOCH.date().isoformat(), "D")
    return (epoch + days.astype("timedelta64[D]")).astype("datetime64[Y]").astype(int) + 1970


def flight_day(gps: float) -> str:
    seconds = gps + (1e9 if gps < 1e9 else 0)
    return (GPS_EPOCH + timedelta(seconds=float(seconds))).date().isoformat()


def _shift(a: np.ndarray, dr: int, dc: int, fill) -> np.ndarray:
    out = np.full_like(a, fill)
    h, w = a.shape
    rs, rd = (slice(0, h - dr), slice(dr, h)) if dr >= 0 else (slice(-dr, h), slice(0, h + dr))
    cs, cd = (slice(0, w - dc), slice(dc, w)) if dc >= 0 else (slice(-dc, w), slice(0, w + dc))
    out[rd, cd] = a[rs, cs]
    return out


def _max3(a: np.ndarray) -> np.ndarray:
    out = a.copy()
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr or dc:
                np.fmax(out, _shift(a, dr, dc, np.nan), out=out)
    return out


def _mean3(a: np.ndarray) -> np.ndarray:
    total = np.zeros(a.shape, dtype=np.float64)
    count = np.zeros(a.shape, dtype=np.int16)
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            s = _shift(a, dr, dc, np.nan)
            ok = ~np.isnan(s)
            total[ok] += s[ok]
            count += ok
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(count > 0, total / count, np.nan).astype(a.dtype)


def fill_gaps(a: np.ndarray) -> np.ndarray:
    """Fill NaN cells (under buildings, water) from a coarser copy of the
    grid, coarse-to-fine, so a 100 m roof is filled in a dozen steps."""
    if not np.isnan(a).any():
        return a
    if np.isnan(a).all():
        raise ValueError("no ground at all")
    h, w = a.shape
    padded = np.full((h + h % 2, w + w % 2), np.nan, dtype=a.dtype)
    padded[:h, :w] = a
    blocks = padded.reshape(padded.shape[0] // 2, 2, padded.shape[1] // 2, 2)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # an all-NaN block
        coarse = fill_gaps(np.nanmean(blocks, axis=(1, 3)))
    up = np.repeat(np.repeat(coarse, 2, axis=0), 2, axis=1)[:h, :w]
    return np.where(np.isnan(a), up, a)


@dataclass
class TileChm:
    ix: np.ndarray  # int32 cell column, floor(x / CELL_M), in the survey's CRS
    iy: np.ndarray  # int32 cell row, floor(y / CELL_M)
    chm_dm: np.ndarray  # int16 canopy height, decimetres
    flown: tuple[str, str] | None
    points: int


def tile_chm(path: Path, survey: PointCloudSurvey, tile: Tile) -> TileChm:
    """One tile's canopy height model: cells at least HEIGHT_MIN_M tall."""
    from shared.las import read_header, read_points

    header = read_header(path)
    check_crs(header.wkt, survey.crs, tile.name,
              ((header.mins[0] + header.maxs[0]) / 2, (header.mins[1] + header.maxs[1]) / 2))
    ix0 = math.floor(header.mins[0] / CELL_M)
    iy0 = math.floor(header.mins[1] / CELL_M)
    width = math.floor(header.maxs[0] / CELL_M) - ix0 + 1
    height = math.floor(header.maxs[1] / CELL_M) - iy0 + 1
    ground = np.full(height * width, np.inf, dtype=np.float32)
    canopy = np.full(height * width, -np.inf, dtype=np.float32)
    ground_classes = np.array(survey.ground, dtype=np.uint8)
    veg_classes = np.array(survey.vegetation, dtype=np.uint8)
    other_year = veg_count = 0
    first = last = None
    for chunk in read_points(path):
        cls = chunk["classification"]
        is_ground = np.isin(cls, ground_classes)
        is_veg = np.isin(cls, veg_classes)
        if survey.min_ndvi is not None:
            red = chunk["red"].astype(np.float32)
            nir = chunk["nir"].astype(np.float32)
            is_veg &= (nir - red) / np.maximum(nir + red, 1) > survey.min_ndvi
        keep = is_ground | is_veg
        cell = ((np.floor(chunk["y"][keep] / CELL_M).astype(np.int64) - iy0) * width
                + np.floor(chunk["x"][keep] / CELL_M).astype(np.int64) - ix0)
        z = chunk["z"][keep].astype(np.float32)
        g = is_ground[keep]
        np.minimum.at(ground, cell[g], z[g])
        np.maximum.at(canopy, cell[~g], z[~g])
        gps = chunk["gps_time"][is_veg]
        if len(gps):
            years = flight_year(gps)
            other_year += int((years != survey.year).sum())
            veg_count += len(gps)
            mine = gps[years == survey.year]
            if len(mine):
                lo, hi = float(mine.min()), float(mine.max())
                first = lo if first is None else min(first, lo)
                last = hi if last is None else max(last, hi)
    if veg_count and other_year > OTHER_YEAR_MAX * veg_count:
        raise ValueError(f"{tile.name}: {other_year} of {veg_count} vegetation returns were not "
                         f"flown in {survey.year}; this ground belongs to another survey")
    ground[np.isinf(ground)] = np.nan
    canopy[np.isinf(canopy)] = np.nan
    ground, canopy = ground.reshape(height, width), canopy.reshape(height, width)
    if np.isnan(canopy).all():
        empty = np.empty(0, np.int32)
        return TileChm(empty, empty, np.empty(0, np.int16), None, header.point_count)
    chm = _max3(canopy) - fill_gaps(ground)
    rows, cols = np.nonzero((chm >= HEIGHT_MIN_M) & (chm <= HEIGHT_MAX_M + 5))
    ix = (cols + ix0).astype(np.int32)
    iy = (rows + iy0).astype(np.int32)
    if tile.core is not None:
        left, bottom, right, top = (math.floor(v / CELL_M) for v in tile.core)
        inside = (ix >= left) & (ix < right) & (iy >= bottom) & (iy < top)
        rows, cols, ix, iy = rows[inside], cols[inside], ix[inside], iy[inside]
    chm_dm = np.round(chm[rows, cols] * 10).astype(np.int16)
    flown = (flight_day(first), flight_day(last)) if first is not None else None
    return TileChm(ix, iy, chm_dm, flown, header.point_count)


# ---------------------------------------------------------------------------
# Stage 2: crowns over a window of the joined CHM
# ---------------------------------------------------------------------------


def top_radius_m(height: np.ndarray | float):
    return np.minimum(TOP_RADIUS_MAX_M, TOP_RADIUS_BASE_M + TOP_RADIUS_PER_M * np.asarray(height))


def _dilate(a: np.ndarray) -> np.ndarray:
    """Max over each cell's 3x3 square (NaN-ignoring), separably."""
    rows = np.fmax(a, np.fmax(_shift(a, 1, 0, np.nan), _shift(a, -1, 0, np.nan)))
    return np.fmax(rows, np.fmax(_shift(rows, 0, 1, np.nan), _shift(rows, 0, -1, np.nan)))


def treetops(chm: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(rows, cols, smoothed heights) of the treetops, tallest first."""
    smooth = _mean3(chm)
    smooth[np.isnan(chm)] = np.nan
    valid = ~np.isnan(smooth)
    reach = np.ceil(top_radius_m(np.nan_to_num(smooth, nan=0.0)) / CELL_M).astype(np.int16)
    candidate = np.zeros(chm.shape, dtype=bool)
    best = smooth
    # A square of half-width k is the k-th dilation of the cell, so each
    # search radius costs one more dilation than the last.
    for k in range(1, int(reach[valid].max(initial=0)) + 1):
        best = _dilate(best)
        here = valid & (reach == k)
        candidate |= here & (smooth >= best)
    rows, cols = np.nonzero(candidate)
    heights = smooth[rows, cols]
    order = np.lexsort((cols, rows, -heights))
    rows, cols, heights = rows[order], cols[order], heights[order]
    # Thin: a plateau, or a bump within a taller top's radius, is that tree.
    taken = np.zeros(chm.shape, dtype=bool)
    keep = np.zeros(len(rows), dtype=bool)
    for i, (r, c, h) in enumerate(zip(rows, cols, heights, strict=True)):
        if taken[r, c]:
            continue
        keep[i] = True
        k = int(math.ceil(float(top_radius_m(h)) / CELL_M))
        r0, r1, c0, c1 = max(0, r - k), min(chm.shape[0], r + k + 1), max(0, c - k), min(chm.shape[1], c + k + 1)
        rr, cc = np.ogrid[r0:r1, c0:c1]
        taken[r0:r1, c0:c1] |= (rr - r) ** 2 + (cc - c) ** 2 <= k * k
    return rows[keep], cols[keep], heights[keep]


def grow(chm: np.ndarray, rows: np.ndarray, cols: np.ndarray, heights: np.ndarray) -> np.ndarray:
    """Label each CHM cell with the treetop (1-based) whose crown takes it.

    Every top grows a ring of cells at a time, into cells at least
    CROWN_FLOOR of its height and no higher than the cell it grows from (plus
    half a metre of noise), never past RADIUS_MAX_M; a cell two crowns reach
    in the same ring goes to the taller.  Only the ring's frontier is
    examined, so the cost is the crowns' area, not the window's."""
    h, w = chm.shape
    labels = np.zeros(h * w, dtype=np.int32)
    n = len(rows)
    if not n:
        return labels.reshape(h, w)
    value = np.nan_to_num(chm, nan=-1.0).ravel()
    floor = np.concatenate([[np.inf], np.maximum(HEIGHT_MIN_M, CROWN_FLOOR * heights)])
    top_h = np.concatenate([[-np.inf], heights])
    top_r = np.concatenate([[0], rows]).astype(np.int64)
    top_c = np.concatenate([[0], cols]).astype(np.int64)
    limit = (RADIUS_MAX_M / CELL_M) ** 2
    fresh = (rows.astype(np.int64) * w + cols).astype(np.int64)
    labels[fresh] = np.arange(1, n + 1)
    steps = ((1, 0), (-1, 0), (0, 1), (0, -1))
    while len(fresh):
        fr, fc = fresh // w, fresh % w
        targets, sources = [], []
        for dr, dc in steps:
            r, c = fr + dr, fc + dc
            ok = (r >= 0) & (r < h) & (c >= 0) & (c < w)
            targets.append(r[ok] * w + c[ok])
            sources.append(fresh[ok])
        target = np.concatenate(targets)
        source = np.concatenate(sources)
        src = labels[source]
        tr, tc = target // w, target % w
        ok = ((labels[target] == 0) & (value[target] >= floor[src])
              & (value[target] <= value[source] + 0.5)
              & ((tr - top_r[src]) ** 2 + (tc - top_c[src]) ** 2 <= limit))
        target, src = target[ok], src[ok]
        if not len(target):
            break
        # Each target cell goes to the tallest top reaching it this ring.
        order = np.lexsort((src, -top_h[src], target))
        target, src = target[order], src[order]
        first = np.ones(len(target), dtype=bool)
        first[1:] = target[1:] != target[:-1]
        fresh = target[first]
        labels[fresh] = src[first]
    return labels.reshape(h, w)


def window_segments(
    chm: np.ndarray,
    origin: tuple[int, int],
    keep: tuple[int, int, int, int],
    survey: PointCloudSurvey,
) -> dict[str, np.ndarray]:
    """The crowns whose top lies in *keep* (cell bounds ix0, iy0, ix1, iy1),
    grown over *chm*: a (rows = north to south) grid whose north-west cell is
    *origin* = (ix, iy).  Positions in the survey's CRS."""
    rows, cols, _ = treetops(chm)
    labels = grow(chm, rows, cols, chm[rows, cols])
    n = len(rows)
    flat = labels.ravel()
    valid = flat > 0
    area = np.bincount(flat[valid], minlength=n + 1)[1:] * CELL_M * CELL_M
    # The 99th percentile of each crown's cells: sort by (crown, height).
    values = chm.ravel()[valid]
    owner = flat[valid]
    order = np.lexsort((values, owner))
    owner, values = owner[order], values[order]
    starts = np.searchsorted(owner, np.arange(1, n + 1))
    counts = np.diff(np.append(starts, len(owner)))
    pick = starts + np.maximum(0, np.ceil(0.99 * counts).astype(int) - 1)
    height = np.where(counts > 0, values[np.minimum(pick, len(values) - 1)], np.nan)
    ix = origin[0] + cols
    iy = origin[1] - rows
    x0, y0, x1, y1 = keep
    inside = ((ix >= x0) & (ix < x1) & (iy >= y0) & (iy < y1) & (area >= AREA_MIN_M2)
              & (height >= HEIGHT_MIN_M) & (height <= HEIGHT_MAX_M))
    x = (ix[inside] + 0.5) * CELL_M
    y = (iy[inside] + 0.5) * CELL_M
    return {
        "segment_id": np.array([f"{survey.label}-{round(a * 10)}-{round(b * 10)}" for a, b in zip(x, y, strict=True)],
                             dtype=object),
        "x": x,
        "y": y,
        "height_m": np.round(height[inside], 2),
        "radius_m": np.round(np.sqrt(area[inside] / math.pi), 2),
    }


def chm_window(cells: dict[str, np.ndarray], bounds: tuple[int, int, int, int]) -> np.ndarray:
    """A dense CHM (metres, NaN where nothing is tall) over cell bounds
    (ix0, iy0, ix1, iy1), rows north to south, from sparse cells."""
    ix0, iy0, ix1, iy1 = bounds
    grid = np.full((iy1 - iy0, ix1 - ix0), np.nan, dtype=np.float32)
    ix, iy, dm = cells["ix"], cells["iy"], cells["chm_dm"]
    inside = (ix >= ix0) & (ix < ix1) & (iy >= iy0) & (iy < iy1)
    r = (iy1 - 1 - iy[inside]).astype(np.int64)
    c = (ix[inside] - ix0).astype(np.int64)
    # Two batches may both hold a cell (a tile on their seam); keep the taller.
    np.fmax.at(grid, (r, c), dm[inside].astype(np.float32) / 10)
    return grid


def survey_segments(
    survey: PointCloudSurvey,
    read_cells: Callable[[tuple[int, int, int, int]], dict[str, np.ndarray]],
    windows: Iterable[tuple[int, int]],
) -> dict[str, list]:
    """Every crown of a survey, one window (`(wx, wy)`, WINDOW_M squares) at a
    time; *read_cells* returns the CHM cells inside cell bounds."""
    from pyproj import Transformer

    to_lonlat = Transformer.from_crs(survey.crs, "EPSG:4326", always_xy=True)
    step = int(WINDOW_M / CELL_M)
    margin = int(MARGIN_M / CELL_M)
    out: dict[str, list] = {"segment_id": [], "latitude": [], "longitude": [], "height_m": [], "radius_m": []}
    count = 0
    for wx, wy in windows:
        keep = (wx * step, wy * step, (wx + 1) * step, (wy + 1) * step)
        bounds = (keep[0] - margin, keep[1] - margin, keep[2] + margin, keep[3] + margin)
        chm = chm_window(read_cells(bounds), bounds)
        if np.isnan(chm).all():
            continue
        found = window_segments(chm, (bounds[0], bounds[3] - 1), keep, survey)
        lon, lat = to_lonlat.transform(found["x"], found["y"])
        out["segment_id"].extend(found["segment_id"].tolist())
        out["latitude"].extend(np.round(lat, 7).tolist())
        out["longitude"].extend(np.round(lon, 7).tolist())
        out["height_m"].extend(found["height_m"].tolist())
        out["radius_m"].extend(found["radius_m"].tolist())
        count += 1
        if count % 50 == 0:
            print(f"{survey.label}: {count} windows, {len(out['segment_id'])} segments", file=sys.stderr)
    return out


# ---------------------------------------------------------------------------
# The staged forms
# ---------------------------------------------------------------------------

WINDOW_CELLS = int(WINDOW_M / CELL_M)
WINDOW_STRIDE = 100_000  # window = wx * stride + wy; a survey CRS's y is under 50,000 km
CELL_STRIDE = 10_000_000  # cell = ix * stride + iy, likewise


def window_of(ix: np.ndarray, iy: np.ndarray) -> np.ndarray:
    return (ix.astype(np.int64) // WINDOW_CELLS) * WINDOW_STRIDE + iy.astype(np.int64) // WINDOW_CELLS


def batch_chm(survey: PointCloudSurvey, batch: int, workdir: Path) -> pa.Table:
    """One batch's canopy height cells (the `lidar_chm.py` source): each tile
    downloaded, reduced and deleted in turn."""
    import pyarrow as pa
    import requests

    from shared.las import check_complete

    tiles = batch_tiles(survey, batch)
    if not tiles:
        raise ValueError(f"{survey.label} batch {batch} has no tiles")
    parts, flown, missing = [], set(), []
    for n, tile in enumerate(tiles, 1):
        started = time.time()
        try:
            path = download(tile.url, workdir / f"{tile.name}.las", check=check_complete)
        except requests.HTTPError as error:
            if error.response is None or error.response.status_code != 404:
                raise
            missing.append(tile.name)
            continue
        try:
            chm = tile_chm(path, survey, tile)
        finally:
            path.unlink(missing_ok=True)
        if chm.flown:
            flown.update(chm.flown)
        parts.append((chm.ix, chm.iy, chm.chm_dm))
        print(f"{survey.label} batch {batch}: {tile.name} ({n}/{len(tiles)}) {chm.points} points, "
              f"{len(chm.ix)} cells, {time.time() - started:.0f} s", file=sys.stderr)
    if len(missing) > MISSING_TILES_MAX * len(tiles):
        raise RuntimeError(f"{survey.label} batch {batch}: {len(missing)} of {len(tiles)} tiles are not served")
    empty = [(np.empty(0, np.int32), np.empty(0, np.int32), np.empty(0, np.int16))]
    ix = np.concatenate([p[0] for p in parts + empty])
    iy = np.concatenate([p[1] for p in parts + empty])
    dm = np.concatenate([p[2] for p in parts + empty])
    # A cell on a seam two tiles both reached keeps the taller reading.
    order = np.lexsort((-dm, iy, ix))
    ix, iy, dm = ix[order], iy[order], dm[order]
    first = np.ones(len(ix), dtype=bool)
    first[1:] = (ix[1:] != ix[:-1]) | (iy[1:] != iy[:-1])
    ix, iy, dm = ix[first], iy[first], dm[first]
    print(f"{survey.label} batch {batch}: {len(ix)} cells from {len(tiles) - len(missing)} tiles, "
          f"flown {sorted(flown)}; not served: {missing}", file=sys.stderr)
    return pa.table({
        "cell": pa.array(ix.astype(np.int64) * CELL_STRIDE + iy, pa.int64()),
        "window": pa.array(window_of(ix, iy), pa.int64()),
        "chm_dm": pa.array(dm, pa.int16()),
    })


def staged_survey_segments(survey: PointCloudSurvey) -> pa.Table:
    """A survey's segments (SEGMENT_SCHEMA), grown from its staged batches.

    Every batch is downloaded (a few MB a tile) and refused if it was staged
    before the survey's watermark; then each 1 km window is grown from the
    cells of it and its neighbours."""
    import tempfile

    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.dataset as ds

    from shared.canopy import SEGMENT_SCHEMA, LIDAR_STAGED_THROUGH
    from shared.ingest import staging_url

    with tempfile.TemporaryDirectory() as tmp:
        files, windows = [], set()
        for batch in range(survey.batches):
            path = download(staging_url(chm_staging_name(survey.label, batch)), Path(tmp) / f"{batch:02d}.parquet")
            stamps = ds.dataset(path).to_table(columns=["staged_through"]).column(0)
            if not len(stamps):
                # Nothing 2 m tall in the whole strip (open water): no row to
                # carry a watermark, and nothing to grow either way.
                print(f"{survey.label} batch {batch}: no canopy cells", file=sys.stderr)
                continue
            staged = pc.min(stamps).as_py()
            watermark = LIDAR_STAGED_THROUGH[survey.label]
            if staged is None or staged.replace(tzinfo=staged.tzinfo or timezone.utc) < watermark:
                raise RuntimeError(f"{survey.label} batch {batch} was staged through {staged}, before "
                                   f"{watermark:%Y-%m-%d}: run lidar-chm-{survey.label.lower().replace('_', '-')}-{batch:02d}")
            files.append(path)
            # One batch's window column at a time: every batch's at once is
            # 400M cells for Amsterdam, which OOM-killed a 7 GB worker.
            windows.update(np.unique(ds.dataset(path).to_table(columns=["window"]).column(0).to_numpy()).tolist())
        cells = ds.dataset(files)

        def read(bounds: tuple[int, int, int, int]) -> dict[str, np.ndarray]:
            ix0, iy0, ix1, iy1 = bounds
            near = [int(w) for w in window_of(np.array([ix0, ix0, ix1 - 1, ix1 - 1]), np.array([iy0, iy1 - 1, iy0, iy1 - 1]))]
            wx = range(min(n // WINDOW_STRIDE for n in near), max(n // WINDOW_STRIDE for n in near) + 1)
            wy = range(min(n % WINDOW_STRIDE for n in near), max(n % WINDOW_STRIDE for n in near) + 1)
            table = cells.to_table(columns=["cell", "chm_dm"], filter=ds.field("window").isin(
                [x * WINDOW_STRIDE + y for x in wx for y in wy]))
            cell = table.column("cell").to_numpy()
            return {"ix": cell // CELL_STRIDE, "iy": cell % CELL_STRIDE, "chm_dm": table.column("chm_dm").to_numpy()}

        found = survey_segments(survey, read, [(int(w) // WINDOW_STRIDE, int(w) % WINDOW_STRIDE) for w in sorted(windows)])
    n = len(found["segment_id"])
    return pa.table({
        "segment_id": found["segment_id"],
        "segment_source": [survey.label] * n,
        "survey_year": [survey.year] * n,
        "latitude": found["latitude"],
        "longitude": found["longitude"],
        "height_m": found["height_m"],
        "radius_m": found["radius_m"],
    }, schema=SEGMENT_SCHEMA)

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb>=2"]
# ///

"""Publish a standard water source around every city, in stable world tiles.

    gs://trilogy_public_models/duckdb/context/overture_water/v1/manifest.json
    gs://trilogy_public_models/duckdb/context/overture_water/v1/tiles/{z}-{x}-{y}.parquet

Run weekly by the `context-overture-water` [[cloud.job]]
(context_overture_water.preql `call`s this script). The source is Overture's
`base/water` and `base/bathymetry`; when Overture publishes a release the
next run rebuilds every tile from it and replaces the files at the same
paths, so maps, studies and models point at one stable asset and get current
water without changing where they read.

What it writes:

- **Tiles.** One GeoParquet per Web Mercator z8 tile (TILE_ZOOM) that any
  city's registry box (`CITY_BOUNDS`) touches, holding every water feature
  (`overture_type = 'water'`, polygons and lines) and bathymetry band
  (`'bathymetry'`) in it, clipped to the z12 cells of the tree blocks' grid
  (`block_key = x * 4096 + y`, data/world/publish_blocks.py). Rows are sorted
  by `block_key` in small row groups, so a reader asking for a city's keys
  fetches the row groups under it and nothing else. A feature spanning cells
  is a piece per cell: dissolve by `id` for the whole shape (`fetch` does).
  A tile is the whole tile, so it is the same file whichever city asked.
- **The manifest.** The Overture release, the zooms, each tile's path, rows
  per type, bytes, sha256 and generation, and the datasets and licences the
  rows came from (water is ODbL, from OpenStreetMap). Written last.

Each upload is atomic but a refresh is not a transaction: while one runs,
some tiles are the new release and some the old. A reader needing one
release throughout checks each tile's generation against the manifest.

A run on the release already published builds only the tiles a new city
adds, and exits `up_to_date` when there are none. A release whose water or
bathymetry pieces on the live tiles fall below KEPT_RATIO of the live ones is
refused and the live tiles keep serving (`--force` overrides it).

Locally, writing nothing to the bucket:

    uv run context/overture_water.py build --dry-run --output-dir /tmp/water --cities USBOS
    uv run context/overture_water.py fetch USBOS /tmp/usbos_water.geojson
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
DATA = HERE.parent
sys.path.insert(0, str(DATA / "world"))
sys.path.insert(0, str(DATA / "website"))
sys.path.insert(0, str(DATA / "raw"))

from publish_blocks import BLOCK_ZOOM, Bucket  # noqa: E402
from publish_homepage import BUCKET, PUBLIC_HOST, HmacClient, PublishError, now_iso, pinned  # noqa: E402
from shared.city_registry import CITY_BOUNDS  # noqa: E402

FORMAT = 1
PREFIX = "duckdb/context/overture_water/v1"
MANIFEST = f"{PREFIX}/manifest.json"
PUBLIC = f"{PUBLIC_HOST}/{BUCKET}/{PREFIX}"
#: The file grid. 220 tiles cover every city (2026-12, 2.0 GB); a city reads one to four.
TILE_ZOOM = 8
#: z12 cells per z8 tile side.
CELLS = 2 ** (BLOCK_ZOOM - TILE_ZOOM)
TYPES = ("water", "bathymetry")
OVERTURE_STAC_CATALOG = "https://stac.overturemaps.org/catalog.json"
OVERTURE_S3 = "s3://overturemaps-us-west-2/release"
#: Small, so a city's keys skip most of a tile.
ROW_GROUP_SIZE = 2_048
#: z8 tiles read from S3 together: the z8 tiles of one z5 tile share a box read.
READ_GROUP_ZOOM = 5
KEPT_RATIO = 0.75
DEFAULT_MEMORY_LIMIT = "2500MB"
MANIFEST_CACHE_CONTROL = "public,max-age=300"
TILE_CACHE_CONTROL = "public,max-age=3600"

#: A tile's columns: Overture's, flattened. `depth` is bathymetry's (metres,
#: the band's shallow edge), the rest water's; `dataset` is the first source.
COLUMNS = (
    ("block_key", "BIGINT"),
    ("overture_type", "VARCHAR"),
    ("id", "VARCHAR"),
    ("subtype", "VARCHAR"),
    ("class", "VARCHAR"),
    ("name", "VARCHAR"),
    ("is_salt", "BOOLEAN"),
    ("is_intermittent", "BOOLEAN"),
    ("level", "INTEGER"),
    ("wikidata", "VARCHAR"),
    ("depth", "INTEGER"),
    ("dataset", "VARCHAR"),
    ("geometry", "GEOMETRY"),
)


def log(message: str) -> None:
    print(f"[overture-water] {message}", flush=True)


# ---------------------------------------------------------------------------
# The grid
# ---------------------------------------------------------------------------


def tile_of(lon: float, lat: float, zoom: int) -> tuple[int, int]:
    """A point's Web Mercator tile, as publish_blocks.tile_sql computes it."""
    n = 2 ** zoom
    lat = min(max(lat, -85.05112878), 85.05112878)
    rad = math.radians(lat)
    x = math.floor((lon + 180.0) / 360.0 * n)
    y = math.floor((1.0 - math.log(math.tan(rad) + 1.0 / math.cos(rad)) / math.pi) / 2.0 * n)
    return min(n - 1, max(0, x)), min(n - 1, max(0, y))


def tile_bounds(x: int, y: int, zoom: int) -> tuple[float, float, float, float]:
    """(west, south, east, north) of a tile, in degrees."""
    n = 2 ** zoom

    def lat(row: int) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / n))))

    return x / n * 360.0 - 180.0, lat(y + 1), (x + 1) / n * 360.0 - 180.0, lat(y)


def box_tiles(box: tuple[float, float, float, float], zoom: int) -> list[tuple[int, int]]:
    """The tiles a registry box `(lat_min, lat_max, lon_min, lon_max)` touches."""
    lat_min, lat_max, lon_min, lon_max = box
    x0, y1 = tile_of(lon_min, lat_min, zoom)
    x1, y0 = tile_of(lon_max, lat_max, zoom)
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def coverage(codes: list[str] | None = None) -> list[tuple[int, int]]:
    """The z8 tiles every city (or the named ones) touches, sorted."""
    boxes = [CITY_BOUNDS[c] for c in codes] if codes else list(CITY_BOUNDS.values())
    return sorted({t for box in boxes for t in box_tiles(box, TILE_ZOOM)})


def city_keys(code: str) -> list[int]:
    """The z12 block keys a city's box touches: what `fetch` reads."""
    return sorted(x * 2 ** BLOCK_ZOOM + y for x, y in box_tiles(CITY_BOUNDS[code], BLOCK_ZOOM))


def tile_name(x: int, y: int) -> str:
    """A tile's stable path under PREFIX."""
    return f"tiles/{TILE_ZOOM}-{x}-{y}.parquet"


def tile_of_key(key: int) -> tuple[int, int]:
    """The z8 tile a z12 block key is in."""
    shift = BLOCK_ZOOM - TILE_ZOOM
    return (key // 2 ** BLOCK_ZOOM) >> shift, (key % 2 ** BLOCK_ZOOM) >> shift


def read_groups(tiles: list[tuple[int, int]]) -> dict[tuple[int, int], list[tuple[int, int]]]:
    """Tiles grouped under their z5 parent, each group one box read from S3."""
    shift = TILE_ZOOM - READ_GROUP_ZOOM
    groups: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for x, y in tiles:
        groups.setdefault((x >> shift, y >> shift), []).append((x, y))
    return groups


# ---------------------------------------------------------------------------
# Releases
# ---------------------------------------------------------------------------


def latest_release() -> str:
    """The current Overture release, or OVERTURE_RELEASE to pin one."""
    pinned = os.environ.get("OVERTURE_RELEASE")
    if pinned:
        return pinned
    with urlopen(OVERTURE_STAC_CATALOG, timeout=60) as resp:
        release = json.loads(resp.read()).get("latest")
    if not release:
        raise PublishError(f"{OVERTURE_STAC_CATALOG} names no latest release; the catalog's shape changed")
    return str(release)


def read_json(url: str) -> dict | None:
    try:
        with urlopen(url, timeout=60) as resp:
            return json.loads(resp.read())
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------


def connect(workdir: Path | None = None, *, remote: bool = True):
    import duckdb

    con = duckdb.connect(str(workdir / "water.duckdb") if workdir else ":memory:")
    con.execute("INSTALL spatial; LOAD spatial;")
    # Longitude first, as Overture is; DuckDB 2 writes no GeoJSON until told.
    con.execute("SET geometry_always_xy = true")
    if remote:
        con.execute("INSTALL httpfs; LOAD httpfs;")
        # Overture's bucket is public: an anonymous secret, so credentials in
        # the environment (another account's, or a proxy's) are never sent.
        con.execute("CREATE OR REPLACE SECRET overture (TYPE s3, PROVIDER config, KEY_ID '', SECRET '', "
                    "REGION 'us-west-2', SCOPE 's3://overturemaps-us-west-2')")
    if workdir:
        con.execute(f"SET temp_directory = '{(workdir / 'tmp').as_posix()}'")
    con.execute(f"SET memory_limit = '{os.environ.get('OVERTURE_WATER_MEMORY_LIMIT', DEFAULT_MEMORY_LIMIT)}'")
    return con


def source_sql(release: str, box: tuple[float, float, float, float]) -> str:
    """Both types inside `box` (west, south, east, north), as COLUMNS less the key."""
    west, south, east, north = box
    where = f"bbox.xmin <= {east} AND bbox.xmax >= {west} AND bbox.ymin <= {north} AND bbox.ymax >= {south}"
    path = f"{OVERTURE_S3}/{release}/theme=base/type="
    return f"""
        SELECT 'water' AS overture_type, id, subtype, class, names.primary AS name, is_salt, is_intermittent,
               level, wikidata, CAST(NULL AS INTEGER) AS depth, sources[1].dataset AS dataset, geometry
        FROM read_parquet('{path}water/*', hive_partitioning = false) WHERE {where}
        UNION ALL
        SELECT 'bathymetry', id, NULL, NULL, NULL, NULL, NULL, NULL, NULL, depth, sources[1].dataset, geometry
        FROM read_parquet('{path}bathymetry/*', hive_partitioning = false) WHERE {where}
    """


def stage(con, relation: str) -> int:
    """Load features into `features`, with their boxes; the rows loaded."""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE features AS
        WITH valid AS (
            SELECT * REPLACE (CASE WHEN ST_IsValid(geometry) THEN geometry ELSE ST_MakeValid(geometry) END AS geometry)
            FROM ({relation}) WHERE geometry IS NOT NULL
        )
        SELECT *, ST_XMin(geometry) AS xmin, ST_XMax(geometry) AS xmax,
               ST_YMin(geometry) AS ymin, ST_YMax(geometry) AS ymax
        FROM valid WHERE NOT ST_IsEmpty(geometry)
    """)
    return con.execute("SELECT count(*) FROM features").fetchone()[0]


def cells_sql(x: int, y: int, zoom: int) -> str:
    """The tiles at `zoom` inside z8 tile (x, y), with their boxes, as VALUES."""
    side = 2 ** (zoom - TILE_ZOOM)
    rows = []
    for cx in range(x * side, (x + 1) * side):
        for cy in range(y * side, (y + 1) * side):
            west, south, east, north = tile_bounds(cx, cy, zoom)
            rows.append(f"({cx}, {cy}, {west!r}, {south!r}, {east!r}, {north!r})")
    return f"(VALUES {', '.join(rows)}) AS c(x, y, west, south, east, north)"


def split_sql(source: str, x: int, y: int, zoom: int, parent: str) -> str:
    """`source`'s pieces cut into the tiles at `zoom`. A piece inside a tile is
    kept whole; any other is intersected with it, keeping only the part of its
    own dimension (a polygon touching a tile's edge is not a line in it)."""
    keep = ", ".join("p." + name for name, _ in COLUMNS[1:-1])
    return f"""
        WITH paired AS (
            SELECT c.x, c.y, {keep}, p.dim,
                   CASE WHEN p.xmin >= c.west AND p.xmax <= c.east AND p.ymin >= c.south AND p.ymax <= c.north
                        THEN p.geometry
                        ELSE ST_CollectionExtract(
                            ST_Intersection(p.geometry, ST_MakeEnvelope(c.west, c.south, c.east, c.north)),
                            CASE p.dim WHEN 2 THEN 3 ELSE 2 END)
                   END AS geometry
            FROM {source} p JOIN {cells_sql(x, y, zoom)}
              ON {parent} AND p.xmin <= c.east AND p.xmax >= c.west AND p.ymin <= c.north AND p.ymax >= c.south
        )
        SELECT *, ST_XMin(geometry) AS xmin, ST_XMax(geometry) AS xmax,
               ST_YMin(geometry) AS ymin, ST_YMax(geometry) AS ymax
        FROM paired WHERE geometry IS NOT NULL AND NOT ST_IsEmpty(geometry)
    """


def clip(con, x: int, y: int) -> None:
    """`features` into `pieces`, one per z12 cell a feature reaches, cut a
    quadtree level at a time: a 400,000-vertex bay is intersected with four
    boxes per level, each a quarter the size of the last, not with 256 cells."""
    source = ("(SELECT *, ST_Dimension(geometry) AS dim FROM features "
              "WHERE ST_Dimension(geometry) >= 1)")
    con.execute(f"CREATE OR REPLACE TEMP TABLE pieces AS {split_sql(source, x, y, TILE_ZOOM, 'true')}")
    for zoom in range(TILE_ZOOM + 1, BLOCK_ZOOM + 1):
        con.execute(f"CREATE OR REPLACE TEMP TABLE pieces AS "
                    f"{split_sql('pieces', x, y, zoom, 'c.x >> 1 = p.x AND c.y >> 1 = p.y')}")


def tile_sql() -> str:
    """`pieces` as a tile's rows, in block order."""
    names = ", ".join(name for name, _ in COLUMNS[1:])
    return (f"SELECT x * {2 ** BLOCK_ZOOM} + y AS block_key, {names} FROM pieces "
            "ORDER BY block_key, overture_type, id")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_tile(con, x: int, y: int, path: Path) -> dict:
    """One tile's file from `features`; its manifest entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    clip(con, x, y)
    con.execute(f"COPY ({tile_sql()}) TO '{path.as_posix()}' "
                f"(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_SIZE})")
    counts = dict(con.execute(
        f"SELECT overture_type, count(*) FROM read_parquet('{path.as_posix()}') GROUP BY 1").fetchall())
    datasets = sorted(r[0] for r in con.execute(
        f"SELECT DISTINCT dataset FROM read_parquet('{path.as_posix()}') WHERE dataset IS NOT NULL").fetchall())
    return {"rows": {t: counts.get(t, 0) for t in TYPES}, "datasets": datasets,
            "bytes": path.stat().st_size, "sha256": digest(path)}


def build_tiles(con, release: str, tiles: list[tuple[int, int]], out: Path, read=source_sql) -> dict[str, dict]:
    """Every tile's file under `out`, read a z5 group at a time; `{name: entry}`."""
    built: dict[str, dict] = {}
    for group in read_groups(tiles).values():
        boxes = [tile_bounds(x, y, TILE_ZOOM) for x, y in group]
        box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        staged = stage(con, read(release, box))
        for x, y in group:
            name = tile_name(x, y)
            built[name] = write_tile(con, x, y, out / name)
        log(f"{len(built)}/{len(tiles)} tiles ({staged:,} features read for {len(group)})")
    return built


# ---------------------------------------------------------------------------
# Manifest and guards
# ---------------------------------------------------------------------------


def totals(tiles: dict[str, dict], names) -> dict[str, int]:
    return {t: sum(tiles[n]["rows"][t] for n in names) for t in TYPES}


def build_manifest(release: str, tiles: dict[str, dict], built_at: str) -> dict:
    return {
        "format": FORMAT,
        "release": release,
        "built_at": built_at,
        "tile_zoom": TILE_ZOOM,
        "block_zoom": BLOCK_ZOOM,
        "source": f"{OVERTURE_S3}/{release}/theme=base/type={{{','.join(TYPES)}}}",
        "attribution": "© Overture Maps Foundation; water © OpenStreetMap contributors (ODbL)",
        "license": "ODbL-1.0 (water); see each row's dataset for bathymetry",
        "datasets": sorted({d for entry in tiles.values() for d in entry["datasets"]}),
        "rows": totals(tiles, tiles),
        "tiles": dict(sorted(tiles.items())),
    }


def validate(manifest: dict, live: dict | None, *, force: bool = False) -> None:
    """Refuse an empty build, or one whose pieces on the live tiles fall below
    KEPT_RATIO of the live ones, per type."""
    if not manifest["tiles"] or not sum(manifest["rows"].values()):
        raise PublishError("no water or bathymetry in any tile; refusing an empty build")
    if live is None or force:
        return
    shared = sorted(set(manifest["tiles"]) & set(live["tiles"]))
    now, before = totals(manifest["tiles"], shared), totals(live["tiles"], shared)
    for kind in TYPES:
        if before[kind] and now[kind] < KEPT_RATIO * before[kind]:
            raise PublishError(
                f"{manifest['release']} has {now[kind]:,} {kind} pieces on {len(shared)} tiles where the live "
                f"{live['release']} has {before[kind]:,}: under {KEPT_RATIO:.0%}; --force to publish it"
            )


def dumps(payload: dict) -> bytes:
    return (json.dumps(payload, indent=2, allow_nan=False) + "\n").encode()


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def build(args) -> int:
    client = HmacClient.from_env()
    if client is None and not args.dry_run:
        raise PublishError("GOOGLE_HMAC_KEY / GOOGLE_HMAC_SECRET are not set")
    bucket = Bucket(client) if client and not args.dry_run else None
    release = args.release or latest_release()
    listed = bucket.listing(f"{PREFIX}/") if bucket else {}
    # Pinned to the listed generation: an unpinned read can be five minutes stale.
    generation = listed.get(MANIFEST, {}).get("generation")
    live = read_json(pinned(f"{PUBLIC}/manifest.json", generation) if generation else f"{PUBLIC}/manifest.json")

    wanted = coverage(args.cities)
    names = {tile_name(*t): t for t in wanted}
    have = {n: e for n, e in (live or {}).get("tiles", {}).items()
            if live["release"] == release and n in names}
    missing = [t for n, t in names.items() if n not in have]
    log(f"release {release} (live: {live['release'] if live else 'none'}): {len(wanted)} tiles cover the cities, "
        f"{len(missing)} to build")
    if not missing:
        print("::trilogy-output name=overture_water kind=status value=up_to_date")
        return 0

    with tempfile.TemporaryDirectory(prefix="overture-water-") as tmp:
        workdir = Path(tmp)
        out = args.output_dir or workdir / "out"
        con = connect(workdir)
        built = build_tiles(con, release, missing, out)
        con.close()
        manifest = build_manifest(release, {**have, **built}, now_iso())
        validate(manifest, live, force=args.force)
        (out / "manifest.json").write_bytes(dumps(manifest))
        log(f"{manifest['rows']['water']:,} water and {manifest['rows']['bathymetry']:,} bathymetry pieces "
            f"in {len(manifest['tiles'])} tiles")
        if bucket is None:
            log(f"dry run: nothing uploaded; files in {out}")
            return 0
        for name in sorted(built):
            key = f"{PREFIX}/{name}"
            manifest["tiles"][name]["generation"] = bucket.put(
                key, (out / name).read_bytes(), content_type="application/vnd.apache.parquet",
                cache_control=TILE_CACHE_CONTROL, if_generation_match=listed.get(key, {}).get("generation", 0))
        bucket.put(MANIFEST, dumps(manifest), content_type="application/json", cache_control=MANIFEST_CACHE_CONTROL,
                   if_generation_match=listed.get(MANIFEST, {}).get("generation", 0))
    print(f"::trilogy-output name=overture_water kind=link value={PUBLIC}/manifest.json")
    return 0


def fetch_sql(base: str, manifest: dict, code: str, *, pieces: bool = False) -> str:
    """A city's water and bathymetry: the tiles its keys fall in, the row
    groups of those keys, dissolved by feature unless `pieces`."""
    keys = city_keys(code)
    files = [f"{base}/{name}" for name in sorted({tile_name(*tile_of_key(k)) for k in keys})
             if name in manifest["tiles"]]
    if not files:
        raise PublishError(f"{code} is in none of the published tiles; it joins on the next run")
    scan = (f"SELECT * FROM read_parquet({files!r}) WHERE block_key BETWEEN {keys[0]} AND {keys[-1]} "
            f"AND block_key IN ({', '.join(map(str, keys))})")
    if pieces:
        return scan
    names = ", ".join(name for name, _ in COLUMNS[1:-1])
    return (f"SELECT {names}, ST_Union_Agg(geometry) AS geometry FROM ({scan}) "
            f"GROUP BY {names} ORDER BY overture_type, id")


def fetch(args) -> int:
    manifest = read_json(f"{PUBLIC}/manifest.json")
    if manifest is None:
        raise PublishError("nothing published yet")
    con = connect(remote=False)
    con.execute("INSTALL httpfs; LOAD httpfs;")
    target = args.output.as_posix()
    options = "(FORMAT gdal, DRIVER 'GeoJSON')" if target.endswith(".geojson") else "(FORMAT parquet)"
    con.execute(f"COPY ({fetch_sql(PUBLIC, manifest, args.city, pieces=args.pieces)}) TO '{target}' {options}")
    log(f"{args.city} from {manifest['release']} written to {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    b = commands.add_parser("build", help="refresh the tiles from the current release (the default)")
    b.add_argument("--release", help="an Overture release still online; default the latest (OVERTURE_RELEASE pins one too)")
    b.add_argument("--cities", nargs="+", choices=sorted(CITY_BOUNDS), help="only these cities' tiles")
    b.add_argument("--dry-run", action="store_true", help="build and validate, never upload")
    b.add_argument("--output-dir", type=Path, help="keep the built files here")
    b.add_argument("--force", action="store_true", help="publish a release the kept-ratio guard refuses")
    f = commands.add_parser("fetch", help="one city's water and bathymetry from the published tiles")
    f.add_argument("city", choices=sorted(CITY_BOUNDS))
    f.add_argument("output", type=Path, help=".parquet or .geojson")
    f.add_argument("--pieces", action="store_true", help="keep the per-cell pieces, undissolved")
    args = parser.parse_args(argv or sys.argv[1:] or ["build"])
    if args.command == "build" and args.cities and not args.dry_run:
        parser.error("--cities builds a partial release: only with --dry-run")
    return fetch(args) if args.command == "fetch" else build(args)


if __name__ == "__main__":
    raise SystemExit(main())

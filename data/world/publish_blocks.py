#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb>=2"]
# ///

"""Publish the map's trees as geo blocks: one parquet per Web Mercator z12 tile.

    gs://trilogy_public_models/duckdb/trees/world/v1/manifest.json
    gs://trilogy_public_models/duckdb/trees/world/v1/blocks/{key}-{hash}.parquet
    gs://trilogy_public_models/duckdb/trees/world/v1/vocab-{hash}.parquet
    gs://trilogy_public_models/duckdb/trees/world/v1/notable-{code}-{hash}.parquet
    gs://trilogy_public_models/duckdb/trees/world/v1/state-{hash}.parquet

Run by the `publish-world-blocks` [[cloud.job]] (`world_tree_blocks.preql`
`call`s this script) after the browser projections. The map reads these and
nothing city-shaped: it fetches the manifest, then the blocks under the camera
(docs/SEAMLESS_WORLD.md), so panning from one inventory into the next needs no
city switch, and a city is a bookmark.

What it reads: **every city's browser projection** (`{code}_tree_browser`,
data/raw/city_derived.preql, one `derived-{code}` job each), each at the generation a listing returned
at the start of the run. The bucket keeps no old generations, so a city
republished while this run reads 404s at the listed one; that city is read at
its live generation instead, and the manifest records that one. No portal, no rollup, no rebuild. The projections
already carry the display name, the growth form and the predictions, so a
block is the same row shape cut along a different line. One more projection of
that shape holds the trees that stand in no city (`NO_CITY`,
data/raw/world_trees.preql); it is read, guarded and listed as a city's is.

What it writes:

- **Blocks.** A block is the z12 tile `key = x * 4096 + y`, the grid the
  desktop's point chunks already use (src/src/workers/cityPoints.ts), and
  holds every tree in it whichever city published it. Rows are in Morton
  order of their z20 tile, so a phone's z14 cell is a contiguous run. A tree
  two neighbouring inventories both publish (an OSM id inside both
  territories) is written once.
- **The vocabulary.** Every distinct value of the string columns the worker
  stores as ENUMs, one file for the world (a few hundred KB).
- **The notable files.** One per city, as every published file is, named in
  that city's manifest entry (`notable`; null when it has none). One row per
  tree whose block row has `notable`
  set: its name, its significance and where that came from. A block carries
  only the bit; the map fetches this file the first time a notable tree's
  card opens (docs/NAMED_TREES_AND_CROWN_POSITION.md). Hundreds of rows.
- **The manifest.** The list of blocks with their row counts and cities, the
  vocabulary's name, and each city's tree count. It is the commit point.

**Blocks, the vocabulary and the notable file are content-addressed** (the name carries a hash
of the bytes) and immutable, so a manifest never points at a file from
another build, a browser may cache a block for a year, and a block whose
trees did not change is not uploaded again. The manifest is written last,
with `x-goog-if-generation-match` on the generation this run read. Files no
manifest still names are deleted once they are RETAIN_DAYS old, which is
longer than any open tab's manifest stays in use.

**A run rebuilds only the blocks whose trees changed.** Nearly every projection
is republished daily, for its watermark, with the trees it had; so each run
fingerprints every city's rows block by block (`state-{hash}.parquet`, which
the manifest names) and compares them with the last run's. A block that
differs is rebuilt with the blocks around it, since a tree two cities publish
can stand on either side of a block's edge, and every other block is carried
over from the live manifest. The result is the full build's, but for a
vocabulary value no tree has any more, which stays, and a tree id two cities
publish more than a block apart, which is written twice. Only an OpenStreetMap
node moved that far between two cities' extracts could be one, until the city
it left is extracted again (a full rebuild counts them: `far_repeats`, none of
187.7 million trees on 2026-12-31). So no full rebuild is scheduled: one
happens when there is nothing to compare with or carry over (`full_reason`),
when this script or DuckDB changed, when most of the world changed
(`FULL_SHARE`), or on `--full`.

**A run that would lose a quarter of the published trees, or a city that was
published, is refused** and the live manifest keeps serving (the same ratio
`@kept` holds every city parquet to; never a row floor).

Locally, against the published projections, writing nothing to the bucket:

    uv run world/publish_blocks.py --dry-run --output-dir /tmp/world

`--full` rebuilds every block.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "website"))

from publish_homepage import (  # noqa: E402
    BUCKET, DATA_VERSION, PUBLIC_HOST, TREES_BASE, HmacClient, PublishError, head_generation, load_cities,
    now_iso, pinned,
)

FORMAT = 1
PREFIX = "duckdb/trees/world/v1"
MANIFEST = f"{PREFIX}/manifest.json"
#: The block grid: Web Mercator tiles at this zoom. The frontend's point
#: chunks are the same tiles (CHUNK_ZOOM in src/src/workers/cityPoints.ts);
#: test_publish_world_blocks.py keeps the two in step.
BLOCK_ZOOM = 12
#: The zoom rows are indexed at before they are cut into blocks.
INDEX_ZOOM = 20
#: Small, so a read of a few cells skips most of a block: a phone fetches
#: only the row groups whose latitude and longitude ranges reach its view
#: (src/src/workers/sparseBlocks.ts). Measured on central Boston's block
#: (129,000 trees, 4.1 MB) for a street view's two cells, 16,000 trees:
#: 10,240-row groups, as the projections are written, were 1.56 MB of it;
#: 4,096 is 0.96 MB; 2,048, the smallest DuckDB writes, is 0.74 MB. 4,096
#: keeps the file its size and its footer (50 KB there) inside the 64 KB the
#: worker reads for it in one request, for every block up to about 165,000
#: trees (fourteen are larger, and take a second); 2,048 grows the file 4%
#: and that footer to 99 KB.
ROW_GROUP_SIZE = 4_096
#: A candidate with fewer trees than this share of the live manifest's is
#: refused (`--force` overrides it, for a deliberate shrink).
KEPT_RATIO = 0.75
#: How long a block no manifest names is kept. A tab holds the manifest it
#: opened with; it re-reads it when a block it names is gone.
RETAIN_DAYS = 3
#: DuckDB's memory limit where the container's own is not known.
DEFAULT_MEMORY_LIMIT = "2500MB"
#: A run whose changed blocks and their surroundings hold more than this share
#: of the trees rebuilds everything: it would read nearly as much anyway.
FULL_SHARE = 0.7
#: Projections fingerprinted, and blocks written, at a time.
WORKERS = 4
#: The block number a city's notable text is fingerprinted under.
NOTABLE_BLOCK = -1
#: The blocks are sorted a strip of the world at a time, whole blocks of about
#: this many trees together. Sorting all 67 million at once filled the
#: worker's scratch disk (2026-12-14, 11.2 GiB spilled); a strip's sort spills
#: about a gigabyte however many trees the map holds.
STRIP_ROWS = 4_000_000
#: The entry of the trees in no city. The map lists no such city, so over them
#: it keeps the bookmark it had.
NO_CITY = {"code": "WORLD", "name": "Outside every city", "country": None, "coordinates": [0.0, 0.0]}
MANIFEST_CACHE_CONTROL = "public,max-age=300"
IMMUTABLE_CACHE_CONTROL = "public,max-age=31536000,immutable"

#: The columns of a block, in order: the projection's, less its watermark and
#: the notable text. A tree's own name and blurb are null on nearly every row,
#: so they live in the city's notable file (NOTABLE_COLUMNS), read when a
#: notable tree's card opens, never in a block every resident row carries.
#: `test_publish_world_blocks.py` holds the worker's read to a subset of it.
COLUMNS = (
    ("tree_id", "VARCHAR"),
    ("city", "VARCHAR"),
    ("data_source", "VARCHAR"),
    ("species", "VARCHAR"),
    ("cultivar", "VARCHAR"),
    ("display_name", "VARCHAR"),
    ("tree_form", "VARCHAR"),
    # True on a tree with a proper name or a significance blurb, null
    # otherwise: an all-null column is a few bytes per row group.
    ("notable", "BOOLEAN"),
    ("plant_date", "DATE"),
    ("diameter_at_breast_height", "DOUBLE"),
    ("crown_width_m", "DOUBLE"),
    # The worker holds these three as FLOAT; a double's low bits are noise
    # that does not compress.
    ("predicted_crown_width_m", "FLOAT"),
    ("height_m", "FLOAT"),
    ("predicted_height_m", "FLOAT"),
    ("latitude", "DOUBLE"),
    ("longitude", "DOUBLE"),
    ("submission_photo_url", "VARCHAR"),
)
#: Columns a projection built before they existed may lack; read as null.
OPTIONAL_COLUMNS = {"cultivar", "crown_width_m", "height_m", "predicted_height_m", "submission_photo_url", "notable"}
#: A block's position, in degrees to seven decimals (about a centimetre).
#: Parquet stores a DECIMAL as its scaled integer (INT32 to nine digits,
#: INT64 past), which the v2 writer delta-packs: over rows in Morton order
#: that is a few bits a tree, where a double's low bits, noise below any
#: survey's precision, were a third of a block. Any reader that casts to
#: DOUBLE reads them unchanged.
BLOCK_TYPES = {"latitude": "DECIMAL(9,7)", "longitude": "DECIMAL(10,7)"}
#: Measurements a block rounds as it writes them, to this many decimals of a
#: metre. An imagery model's crown estimate is a float32 widened to a double:
#: its low bits are not a measurement, and a centimetre is finer than any
#: inventory records a crown. 3% of San Francisco's block.
BLOCK_ROUNDED = {"crown_width_m": 2}
#: The columns of a block file as written.
BLOCK_COLUMNS = tuple((name, BLOCK_TYPES.get(name, kind)) for name, kind in COLUMNS)
#: Parquet's v2 writer: delta-packed integers, byte-stream-split floats and
#: delta-length strings, where v1 wrote them plain. Blocks only.
BLOCK_PARQUET_VERSION = "V2"
#: The string columns the worker stores as ENUMs (CITY_ENUM_TYPES in
#: src/src/workers/cityTables.ts), as `kind` in the vocabulary file.
VOCAB_COLUMNS = ("city", "data_source", "species", "cultivar", "display_name")
#: The notable file's columns: the text a notable tree's card shows, keyed by
#: the block row it belongs to. A projection without one reads it as null.
NOTABLE_COLUMNS = (
    ("tree_id", "VARCHAR"),
    ("city", "VARCHAR"),
    ("tree_name", "VARCHAR"),
    ("significance", "VARCHAR"),
    ("significance_source", "VARCHAR"),
)


def log(message: str) -> None:
    print(f"[world-blocks] {message}", flush=True)


def projection_url(code: str) -> str:
    return f"{TREES_BASE}/{code.lower()}_tree_browser_v{DATA_VERSION}.parquet"


def block_name(key: int, digest: str) -> str:
    return f"blocks/{key}-{digest}.parquet"


def vocab_name(digest: str) -> str:
    return f"vocab-{digest}.parquet"


def notable_name(code: str, digest: str) -> str:
    return f"notable-{code.lower()}-{digest}.parquet"


def state_name(digest: str) -> str:
    return f"state-{digest}.parquet"


def optional(value: str, name: str) -> str:
    """*value* as the nullable Parquet column *name*, whatever the table holds.

    DuckDB 2 writes a column REQUIRED when its table's statistics have no
    null, so a file's bytes, and its name, would change with rows it does not
    hold. The CASE hides those statistics. `tree_id`, its test, is never null."""
    return name if name == "tree_id" else f"CASE WHEN tree_id IS NOT NULL THEN {value} END AS {name}"


def builder_version() -> str:
    """What the blocks' bytes and the fingerprints depend on besides the trees."""
    import duckdb

    return hashlib.sha256(Path(__file__).read_bytes() + duckdb.__version__.encode()).hexdigest()[:16]


@dataclass
class Report:
    """What a run did and how long each step took, for its output."""

    facts: dict = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)

    @contextmanager
    def step(self, name: str):
        started = time.monotonic()
        try:
            yield
        finally:
            self.seconds[name] = round(self.seconds.get(name, 0) + time.monotonic() - started, 1)
            log(f"{name}: {self.seconds[name]:.1f} s")


# ---------------------------------------------------------------------------
# GCS
# ---------------------------------------------------------------------------


class Bucket:
    """The listing, upload and delete this job needs, over the homepage
    publisher's signed XML client."""

    def __init__(self, client: HmacClient):
        self.client = client

    def listing(self, prefix: str) -> dict[str, dict]:
        """`{object name: {generation, modified, size}}` under `prefix`."""
        found: dict[str, dict] = {}
        marker = ""
        while True:
            query = {"prefix": prefix, **({"marker": marker} if marker else {})}
            try:
                with urlopen(self.client._signed("GET", f"/{BUCKET}", {}, b"", query), timeout=60) as resp:
                    root = ElementTree.fromstring(resp.read())
            except HTTPError as exc:
                raise PublishError(f"listing gs://{BUCKET}/{prefix}: HTTP {exc.code} {exc.read()[:300]!r}") from exc
            ns = {"s3": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
            tag = (lambda t: f"s3:{t}") if ns else (lambda t: t)
            for item in root.findall(tag("Contents"), ns):
                name = item.findtext(tag("Key"), namespaces=ns)
                found[name] = {
                    "generation": int(item.findtext(tag("Generation"), namespaces=ns)),
                    "size": int(item.findtext(tag("Size"), namespaces=ns)),
                    "modified": datetime.fromisoformat(
                        item.findtext(tag("LastModified"), namespaces=ns).replace("Z", "+00:00")
                    ),
                }
                marker = name
            if (root.findtext(tag("IsTruncated"), namespaces=ns) or "false").lower() != "true":
                return found

    def put(self, name: str, body: bytes, *, content_type: str, cache_control: str,
            if_generation_match: int | None = None) -> int:
        headers = {"content-type": content_type, "cache-control": cache_control}
        if if_generation_match is not None:
            headers["x-goog-if-generation-match"] = str(if_generation_match)
        try:
            with urlopen(self.client._signed("PUT", f"/{BUCKET}/{name}", headers, body), timeout=300) as resp:
                return int(resp.headers["x-goog-generation"])
        except HTTPError as exc:
            if exc.code == 412:
                raise PublishError(
                    f"gs://{BUCKET}/{name} moved past generation {if_generation_match} during this run; "
                    "another publisher won, so this run's candidate is dropped"
                ) from exc
            raise PublishError(f"writing gs://{BUCKET}/{name}: HTTP {exc.code} {exc.read()[:300]!r}") from exc

    def delete(self, name: str, generation: int) -> None:
        """Delete exactly the generation that was listed; an object replaced since is left."""
        try:
            with urlopen(self.client._signed("DELETE", f"/{BUCKET}/{name}", {}, b"", {"generation": str(generation)}),
                         timeout=60):
                pass
        except HTTPError as exc:
            if exc.code != 404:
                raise PublishError(f"deleting gs://{BUCKET}/{name}: HTTP {exc.code} {exc.read()[:300]!r}") from exc


def read_live(bucket: Bucket | None, listed: dict[str, dict]) -> tuple[dict | None, int]:
    """The published manifest and its generation; (None, 0) before the first publish."""
    url = f"{PUBLIC_HOST}/{BUCKET}/{MANIFEST}"
    generation = listed[MANIFEST]["generation"] if MANIFEST in listed else (None if bucket else head_generation(url))
    if not generation:
        return None, 0
    with urlopen(pinned(url, generation), timeout=60) as resp:
        return json.loads(resp.read()), generation


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------


def tile_sql(lon: str, lat: str, zoom: int) -> tuple[str, str]:
    """A point's Web Mercator tile at `zoom`, as the worker computes it
    (cityShape in src/src/workers/cityTables.ts)."""
    n = 2 ** zoom
    clamped = f"LEAST(GREATEST({lat}, -85.05112878), 85.05112878)"
    x = f"LEAST({n - 1}, GREATEST(0, CAST(floor((({lon} + 180.0) / 360.0) * {n}) AS INTEGER)))"
    y = (f"LEAST({n - 1}, GREATEST(0, CAST(floor((1.0 - ln(tan(radians({clamped})) + 1.0 / cos(radians({clamped}))) "
         f"/ pi()) / 2.0 * {n}) AS INTEGER)))")
    return x, y


def morton_sql(x: str, y: str, bits: int) -> str:
    """The low `bits` of x and y interleaved: a z-order key within a block."""
    return " | ".join(
        f"((({x} >> {i}) & 1) << {2 * i}) | ((({y} >> {i}) & 1) << {2 * i + 1})" for i in range(bits)
    )


def memory_limit() -> str:
    """DuckDB's memory limit: half the container's, whose file cache wants the rest."""
    if set_by_hand := os.environ.get("WORLD_BLOCKS_MEMORY_LIMIT"):
        return set_by_hand
    try:
        return f"{int(Path('/sys/fs/cgroup/memory.max').read_text()) // 2_000_000}MB"
    except (OSError, ValueError):  # no container, or one without a limit ("max")
        return DEFAULT_MEMORY_LIMIT


def connect(workdir: Path):
    import duckdb

    con = duckdb.connect(str(workdir / "world.duckdb"))
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute(f"SET temp_directory = '{(workdir / 'tmp').as_posix()}'")
    # DuckDB sizes itself to the host's memory, not the container's: without a
    # limit the sort over the world's rows is what gets the job killed. Past
    # the limit it spills to the temp directory above.
    con.execute(f"SET memory_limit = '{memory_limit()}'")
    return con


# A pinned projection that 404s was replaced after the run listed it (the
# bucket keeps no old generations): a city job published while this one read.
# `repin` names the live generation instead, at most this many times a city.
REPIN_ATTEMPTS = 3


def gone(exc: Exception) -> bool:
    """*exc* is a 404 on the object a read named."""
    import duckdb

    return isinstance(exc, duckdb.HTTPException) and (
        getattr(exc, "status_code", None) == 404 or "404" in str(exc)
    )


def reread(con, code: str, source: str, read: Callable, repin=None) -> None:
    """`read(con, code, source)` in one transaction, at the live source when the pinned one is gone."""
    for attempt in range(REPIN_ATTEMPTS + 1):
        con.execute("BEGIN TRANSACTION")
        try:
            read(con, code, source)
        except Exception as exc:
            con.execute("ROLLBACK")
            if repin is None or attempt == REPIN_ATTEMPTS or not gone(exc):
                raise
            source = repin(code)
            continue
        con.execute("COMMIT")
        return


def load_rows(con, sources: dict[str, str], repin=None, *, wanted: bool = False) -> dict[str, int]:
    """Every source's positioned rows into `staged`, with their block and their
    z-order key in it.
    Returns the rows read per city code.

    *repin(code)* -> source, when given, is asked for a city's live source
    when its pinned one is gone (see REPIN_ATTEMPTS); each city's rows load in
    one transaction, so a read that fails part way leaves nothing behind.

    *wanted* loads only the trees in the blocks of the table `wanted`, and
    every notable row."""
    con.execute(
        "CREATE OR REPLACE TABLE staged ("
        + ", ".join(f"{name} {kind}" for name, kind in COLUMNS)
        + ", block INTEGER, morton INTEGER)"
    )
    con.execute(
        "CREATE OR REPLACE TABLE notable_staged (" + ", ".join(f"{name} {kind}" for name, kind in NOTABLE_COLUMNS)
        + ", block INTEGER)"
    )
    load = partial(load_source, wanted=True) if wanted else load_source
    read: dict[str, int] = {}
    for code, source in sources.items():
        reread(con, code, source, load, repin)
        read[code] = con.execute("SELECT count(*) FROM staged WHERE city = ?", [code]).fetchone()[0]
    return read


def projection_columns(con, code: str, source: str) -> set[str]:
    have = {row[0] for row in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{source}')").fetchall()}
    missing = [name for name, _ in COLUMNS if name not in have and name not in OPTIONAL_COLUMNS]
    if missing:
        raise PublishError(f"{code}: projection lacks {missing}")
    return have


def positioned_sql(source: str, have: set[str], columns: Iterable[tuple[str, str]], where: str = "") -> str:
    """The projection's rows that have a position, as *columns*, with their z20 tile (`xt`, `yt`)."""
    x, y = tile_sql("longitude", "latitude", INDEX_ZOOM)
    select = ", ".join(f"CAST({name if name in have else 'NULL'} AS {kind}) AS {name}" for name, kind in columns)
    return (
        f"SELECT {select}, {x} AS xt, {y} AS yt FROM read_parquet('{source}') "
        f"WHERE latitude IS NOT NULL AND longitude IS NOT NULL AND tree_id IS NOT NULL{where}"
    )


BLOCK_SHIFT = INDEX_ZOOM - BLOCK_ZOOM
#: The block of a z20 tile.
BLOCK_SQL = f"(xt >> {BLOCK_SHIFT}) * {2 ** BLOCK_ZOOM} + (yt >> {BLOCK_SHIFT})"


def load_source(con, code: str, source: str, *, wanted: bool = False) -> None:
    """One projection's rows into `staged` and its notable rows into `notable_staged`."""
    have = projection_columns(con, code, source)
    con.execute(
        f"INSERT INTO staged SELECT * EXCLUDE (xt, yt), {BLOCK_SQL} AS block, {morton_sql('xt', 'yt', BLOCK_SHIFT)} AS morton "
        f"FROM ({positioned_sql(source, have, COLUMNS)})"
        + (f" WHERE {BLOCK_SQL} IN (SELECT block FROM wanted)" if wanted else "")
    )
    if "notable" in have:
        con.execute(
            f"INSERT INTO notable_staged SELECT * EXCLUDE (xt, yt), {BLOCK_SQL} AS block "
            f"FROM ({positioned_sql(source, have, NOTABLE_COLUMNS, ' AND notable')})"
        )


# ---------------------------------------------------------------------------
# What changed
# ---------------------------------------------------------------------------

STATE_COLUMNS = "city VARCHAR, block INTEGER, rows BIGINT, fingerprint VARCHAR"


def fingerprint_sql(columns: Iterable[tuple[str, str]]) -> str:
    """A group's rows as one number, whatever order they are read in."""
    return f"CAST(sum(CAST(hash({', '.join(name for name, _ in columns)}) AS HUGEINT)) AS VARCHAR)"


def fingerprint_source(con, code: str, source: str) -> None:
    """One projection's fingerprints into `state`, reading it once and keeping no row."""
    have = projection_columns(con, code, source)
    con.execute(
        f"INSERT INTO state SELECT city, {BLOCK_SQL} AS block, count(*), {fingerprint_sql(COLUMNS)} "
        f"FROM ({positioned_sql(source, have, COLUMNS)}) GROUP BY ALL"
    )
    if "notable" in have:
        con.execute(
            f"INSERT INTO state SELECT city, {NOTABLE_BLOCK}, count(*), {fingerprint_sql(NOTABLE_COLUMNS)} "
            f"FROM ({positioned_sql(source, have, NOTABLE_COLUMNS, ' AND notable')}) GROUP BY ALL"
        )


def fingerprint_staged(con) -> None:
    """`state` from the rows a full build loaded: what `fingerprint_source` answers for each."""
    con.execute(f"CREATE OR REPLACE TABLE state ({STATE_COLUMNS})")
    con.execute(f"INSERT INTO state SELECT city, block, count(*), {fingerprint_sql(COLUMNS)} FROM staged GROUP BY 1, 2")
    con.execute(
        f"INSERT INTO state SELECT city, {NOTABLE_BLOCK}, count(*), {fingerprint_sql(NOTABLE_COLUMNS)} "
        "FROM notable_staged GROUP BY 1"
    )


def fingerprint_sources(con, sources: dict[str, str], unchanged: set[str], repin=None) -> None:
    """`state` for every source: read from each, or copied from `live_state` for the *unchanged*."""
    con.execute(f"CREATE OR REPLACE TABLE state ({STATE_COLUMNS})")
    for code in sorted(unchanged):
        con.execute("INSERT INTO state SELECT * FROM live_state WHERE city = ?", [code])

    def scan(item: tuple[str, str]) -> None:
        with con.cursor() as cursor:
            reread(cursor, *item, fingerprint_source, repin)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        list(pool.map(scan, [(code, source) for code, source in sources.items() if code not in unchanged]))


def with_neighbours(blocks: Iterable[int]) -> set[int]:
    """*blocks* and the eight around each."""
    side = 2 ** BLOCK_ZOOM
    return {
        ((key // side + dx) % side) * side + key % side + dy
        for key in blocks for dx in (-1, 0, 1) for dy in (-1, 0, 1)
        if 0 <= key % side + dy < side
    }


def changed_blocks(con) -> set[int]:
    """The blocks some city's trees changed in since `live_state`."""
    return {row[0] for row in con.execute(f"""
        SELECT DISTINCT block FROM live_state l FULL JOIN state s USING (city, block)
        WHERE block <> {NOTABLE_BLOCK} AND (l.rows IS DISTINCT FROM s.rows OR l.fingerprint IS DISTINCT FROM s.fingerprint)
    """).fetchall()}


def set_table(con, name: str, blocks: set[int]) -> None:
    con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT unnest(?::INTEGER[]) AS block", [sorted(blocks)])


def build_world(con) -> int:
    """`world`: `staged` with one row per tree id.

    A tree id two cities publish is one tree (an OpenStreetMap node inside
    two territories); the first city by code keeps it, so a rebuild keeps
    the same one. Few rows are repeated, so they are found by a hash of the
    id and only they are ranked: ranking every row would sort the world.

    Returns how many ids are repeated in blocks that do not touch, the
    repeats `build_changed` cannot see."""
    con.execute("""
        CREATE OR REPLACE TEMP TABLE repeated AS
        SELECT hash(tree_id) AS h FROM staged GROUP BY 1 HAVING count(*) > 1
    """)
    side = 2 ** BLOCK_ZOOM
    far = con.execute(f"""
        SELECT count(*) FROM (
            SELECT tree_id FROM staged WHERE hash(tree_id) IN (SELECT h FROM repeated) GROUP BY 1
            HAVING max(block // {side}) - min(block // {side}) > 1 OR max(block % {side}) - min(block % {side}) > 1)
    """).fetchone()[0]
    con.execute("""
        DELETE FROM staged WHERE rowid IN (
            SELECT row FROM (
                SELECT rowid AS row,
                    row_number() OVER (PARTITION BY tree_id ORDER BY city, latitude, longitude, rowid) AS place
                FROM staged WHERE hash(tree_id) IN (SELECT h FROM repeated)
            ) WHERE place > 1
        )
    """)
    con.execute("DROP TABLE repeated")
    con.execute("DROP TABLE IF EXISTS world")
    con.execute("ALTER TABLE staged RENAME TO world")
    return far


def strips(blocks: list[dict], rows: int) -> list[list[dict]]:
    """*blocks* (in key order) cut into runs of about *rows* trees; a block is never split."""
    runs: list[list[dict]] = []
    held = 0
    for block in blocks:
        if not runs or held + block["rows"] > rows:
            runs.append([])
            held = 0
        runs[-1].append(block)
        held += block["rows"]
    return runs


def write_files(con, out: Path, live_vocab: str | None = None) -> tuple[list[dict], str, dict[str, str]]:
    """The block files, the vocabulary and each city's notable file into
    `out`, named by content. Returns the blocks (`key`, `rows`, `hash`,
    `cities`), the vocabulary's name and the notable files' names by city
    code (only cities with a notable tree).

    With *live_vocab*, the live vocabulary's address, `world` is the rebuilt
    blocks alone (the table `rebuilt`): the vocabulary adds to the live one,
    and a notable row outside them is kept if `live_notable` has it."""
    (out / "blocks").mkdir(parents=True, exist_ok=True)

    def written(name: str) -> str:
        if name in BLOCK_TYPES:
            return optional(f"CAST({name} AS {BLOCK_TYPES[name]})", name)
        if name in BLOCK_ROUNDED:
            return optional(f"round({name}, {BLOCK_ROUNDED[name]})", name)
        return optional(name, name)

    names = ", ".join(written(name) for name, _ in COLUMNS)
    options = f"FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE {ROW_GROUP_SIZE}"
    block_options = f"{options}, PARQUET_VERSION {BLOCK_PARQUET_VERSION}"

    by_block: dict[int, dict] = {}
    for key, city, rows in con.execute(
        "SELECT block, city, count(*) FROM world GROUP BY 1, 2 ORDER BY 1, 2"
    ).fetchall():
        entry = by_block.setdefault(key, {"key": key, "rows": 0, "cities": {}})
        entry["rows"] += rows
        entry["cities"][city] = rows

    def write_block(entry: dict) -> None:
        scratch = out / "blocks" / f"_writing-{entry['key']}.parquet"
        with con.cursor() as cursor:
            cursor.execute(
                f"COPY (SELECT {names} FROM strip WHERE block = {entry['key']} ORDER BY morton, tree_id) "
                f"TO '{scratch.as_posix()}' ({block_options})"
            )
        entry["hash"] = hashlib.sha256(scratch.read_bytes()).hexdigest()[:16]
        scratch.replace(out / block_name(entry["key"], entry["hash"]))

    for strip in strips(list(by_block.values()), STRIP_ROWS):
        con.execute(
            "CREATE OR REPLACE TABLE strip AS SELECT * FROM world "
            f"WHERE block BETWEEN {strip[0]['key']} AND {strip[-1]['key']} ORDER BY block, morton, tree_id"
        )
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            list(pool.map(write_block, strip))
    con.execute("DROP TABLE IF EXISTS strip")

    vocab_scratch = out / "_vocab.parquet"
    union = " UNION ALL ".join(
        f"SELECT '{column}' AS kind, {column} AS value FROM world WHERE {column} IS NOT NULL GROUP BY 2"
        for column in VOCAB_COLUMNS
    )
    if live_vocab:
        union = f"{union} UNION SELECT kind, value FROM read_parquet('{live_vocab}')"
    con.execute(f"COPY (SELECT kind, value FROM ({union}) ORDER BY kind, value) TO '{vocab_scratch.as_posix()}' ({options})")
    vocab = vocab_name(hashlib.sha256(vocab_scratch.read_bytes()).hexdigest()[:16])
    vocab_scratch.replace(out / vocab)

    # The row the world kept: a tree two cities publish is one block row, so
    # it is one notable row, under the city that block row names.
    notable_scratch = out / "_notable.parquet"
    notable_names = ", ".join(f"n.{name}" for name, _ in NOTABLE_COLUMNS)
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE notable_kept AS SELECT {notable_names} "
        "FROM notable_staged n JOIN world w USING (tree_id, city) WHERE w.notable"
        + (f" UNION ALL SELECT {notable_names} FROM notable_staged n SEMI JOIN live_notable USING (tree_id, city) "
           "WHERE n.block NOT IN (SELECT block FROM rebuilt)" if live_vocab else "")
    )
    notable_written = ", ".join(optional(name, name) for name, _ in NOTABLE_COLUMNS)
    notable: dict[str, str] = {}
    for (code,) in con.execute("SELECT DISTINCT city FROM notable_kept ORDER BY 1").fetchall():
        con.execute(
            f"COPY (SELECT {notable_written} FROM notable_kept WHERE city = '{code}' ORDER BY tree_id) "
            f"TO '{notable_scratch.as_posix()}' ({options})"
        )
        notable[code] = notable_name(code, hashlib.sha256(notable_scratch.read_bytes()).hexdigest()[:16])
        notable_scratch.replace(out / notable[code])
    return list(by_block.values()), vocab, notable


@dataclass
class Built:
    """A candidate's parts: every block of the world, those in `out` and those the live manifest has."""

    blocks: list[dict]
    vocab: str
    notable: dict[str, str]
    state: str


def write_state(con, out: Path) -> str:
    scratch = out / "_state.parquet"
    con.execute(f"COPY (SELECT * FROM state ORDER BY city, block) TO '{scratch.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
    name = state_name(hashlib.sha256(scratch.read_bytes()).hexdigest()[:16])
    scratch.replace(out / name)
    return name


def build_all(con, out: Path, sources: dict[str, str], repin, report: Report) -> Built:
    with report.step("load"):
        read = load_rows(con, sources, repin)
    with report.step("fingerprint"):
        fingerprint_staged(con)
    with report.step("dedup"):
        report.facts["far_repeats"] = build_world(con)
    with report.step("write"):
        blocks, vocab, notable = write_files(con, out)
        state = write_state(con, out)
    report.facts |= {"rows_read": sum(read.values()), "blocks_rebuilt": len(blocks)}
    return Built(blocks, vocab, notable, state)


def live_blocks(live: dict) -> list[dict]:
    """The live manifest's blocks as `write_files` describes them."""
    codes = [c["code"] for c in live["cities"]]
    return [
        {"key": key, "rows": rows, "hash": digest,
         "cities": {codes[i]: n for i, n in zip(cities[0::2], cities[1::2])}}
        for key, rows, digest, cities in live["blocks"]
    ]


def build_changed(con, out: Path, sources: dict[str, str], inputs: dict[str, int | None], live: dict,
                  live_file: Callable[[str], str], repin, reread_live, report: Report) -> Built | None:
    """The live world with the blocks that changed rebuilt; None when too much of it did.

    *live_file(name)* is where a live file is read. *repin* records the
    generation it answers and *reread_live* does not: a projection replaced
    after its fingerprints were taken has to look changed to the next run."""
    with report.step("fingerprint"):
        con.execute(f"CREATE OR REPLACE TABLE live_state AS SELECT * FROM read_parquet('{live_file(live['state'])}')")
        published = {c["code"]: c["generation"] for c in live["cities"]}
        unchanged = {code for code in sources if inputs.get(code) and inputs[code] == published.get(code)}
        fingerprint_sources(con, sources, unchanged, repin)
        changed = changed_blocks(con)
    rebuilt = with_neighbours(changed)
    # One ring further: whether a tree at the edge of `rebuilt` is another city's too.
    set_table(con, "rebuilt", rebuilt)
    set_table(con, "wanted", with_neighbours(rebuilt))
    share = con.execute(f"""
        SELECT coalesce(sum(rows) FILTER (block IN (SELECT block FROM wanted)) / sum(rows), 0)
        FROM state WHERE block <> {NOTABLE_BLOCK}
    """).fetchone()[0]
    report.facts |= {"cities_read": len(sources) - len(unchanged), "blocks_changed": len(changed), "share_loaded": round(share, 3)}
    if share > FULL_SHARE:
        return None

    touched = {row[0] for row in con.execute(f"""
        SELECT city FROM state WHERE block IN (SELECT block FROM wanted)
        UNION
        SELECT city FROM live_state l FULL JOIN state s USING (city, block)
        WHERE block = {NOTABLE_BLOCK} AND l.fingerprint IS DISTINCT FROM s.fingerprint
    """).fetchall()}
    with report.step("load"):
        read = load_rows(con, {code: source for code, source in sources.items() if code in touched}, reread_live, wanted=True)
        texts = [live_file(c["notable"]) for c in live["cities"] if c["code"] in touched and c.get("notable")]
        con.execute("CREATE OR REPLACE TABLE live_notable (tree_id VARCHAR, city VARCHAR)")
        if texts:
            con.execute(f"INSERT INTO live_notable SELECT tree_id, city FROM read_parquet({texts})")
    with report.step("dedup"):
        build_world(con)
        con.execute("DELETE FROM world WHERE block NOT IN (SELECT block FROM rebuilt)")
    with report.step("write"):
        blocks, vocab, notable = write_files(con, out, live_file(live["vocab"]))
        state = write_state(con, out)
    report.facts |= {"rows_read": sum(read.values()), "blocks_rebuilt": len(blocks)}
    kept = [block for block in live_blocks(live) if block["key"] not in rebuilt]
    carried = {c["code"]: c["notable"] for c in live["cities"] if c.get("notable") and c["code"] not in touched}
    return Built(kept + blocks, vocab, carried | notable, state)


def full_reason(live: dict | None) -> str | None:
    """Why this run has to rebuild every block, or None."""
    if live is None:
        return "nothing is published"
    build = live.get("build")
    if not live.get("state") or not build:
        return "the live manifest has no fingerprints"
    if build["version"] != builder_version():
        return "the builder changed"
    return None


def build_manifest(cities: list[dict], blocks: list[dict], vocab: str, notable: dict[str, str],
                   inputs: dict[str, int | None], generated_at: str, state: str | None = None,
                   full_at: str | None = None) -> dict:
    """The manifest: what the map fetches first.

    `blocks` rows are `[key, rows, hash, [city index, rows, ...]]`, the city
into `cities`; a block's file is `blocks/{key}-{hash}.parquet`. `state` and
    `build` are the next run's (`build_changed`), not the map's."""
    trees: dict[str, int] = {}
    count: dict[str, int] = {}
    for block in blocks:
        for code, rows in block["cities"].items():
            trees[code] = trees.get(code, 0) + rows
            count[code] = count.get(code, 0) + 1
    listed = [c for c in cities if trees.get(c["code"])]
    index = {c["code"]: i for i, c in enumerate(listed)}
    unknown = sorted(set(trees) - set(index))
    if unknown:
        raise PublishError(f"rows carry city codes the registry does not list: {unknown}")
    return {
        "format": FORMAT,
        "generated_at": generated_at,
        "block_zoom": BLOCK_ZOOM,
        "columns": [name for name, _ in COLUMNS],
        "vocab": vocab,
        "state": state,
        "build": {"version": builder_version(), "full_at": full_at or generated_at},
        "trees": sum(block["rows"] for block in blocks),
        "cities": [
            {"code": c["code"], "name": c["name"], "center": c["coordinates"], "trees": trees[c["code"]],
             "blocks": count[c["code"]], "notable": notable.get(c["code"]), "generation": inputs.get(c["code"])}
            for c in listed
        ],
        "blocks": [
            [block["key"], block["rows"], block["hash"],
             [v for code, rows in sorted(block["cities"].items(), key=lambda kv: index[kv[0]]) for v in (index[code], rows)]]
            for block in sorted(blocks, key=lambda b: b["key"])
        ],
    }


def validate(manifest: dict, live: dict | None, *, force: bool = False) -> None:
    """Refuse a candidate that contradicts itself or loses what is published."""
    blocks = manifest["blocks"]
    if not blocks:
        raise PublishError("no blocks: every projection was empty or unreadable")
    keys = [b[0] for b in blocks]
    if len(set(keys)) != len(keys):
        raise PublishError("a block key appears twice")
    per_axis = 2 ** manifest["block_zoom"]
    for key, rows, digest, city_rows in blocks:
        if not (0 <= key < per_axis * per_axis) or rows <= 0 or len(digest) != 16:
            raise PublishError(f"block {key}: bad entry ({rows} rows, hash {digest!r})")
        if sum(city_rows[1::2]) != rows or any(not 0 <= i < len(manifest["cities"]) for i in city_rows[0::2]):
            raise PublishError(f"block {key}: its cities do not add up to its {rows} rows")
    if sum(b[1] for b in blocks) != manifest["trees"]:
        raise PublishError("the blocks do not add up to the manifest's tree count")
    if sum(c["trees"] for c in manifest["cities"]) != manifest["trees"]:
        raise PublishError("the cities do not add up to the manifest's tree count")
    if live is None or force:
        return
    if manifest["trees"] < KEPT_RATIO * live["trees"]:
        raise PublishError(
            f"candidate holds {manifest['trees']:,} trees against {live['trees']:,} published: "
            f"under {KEPT_RATIO:.0%} of them (--force publishes it anyway)"
        )
    lost = sorted({c["code"] for c in live["cities"]} - {c["code"] for c in manifest["cities"]})
    if lost:
        raise PublishError(f"published cities are missing from the candidate: {lost} (--force publishes it anyway)")


def content_of(manifest: dict) -> dict:
    """The manifest without what changes on a run that changed nothing."""
    body = {k: v for k, v in manifest.items() if k != "generated_at"}
    body["cities"] = [{k: v for k, v in c.items() if k != "generation"} for c in manifest["cities"]]
    return body


def referenced(manifest: dict | None) -> set[str]:
    """Object names (under PREFIX) a manifest points at: blocks, the
    vocabulary, the fingerprints and each city's notable file (a manifest of 2026-11-16 named
    one world file at the top level instead)."""
    if manifest is None:
        return set()
    notable = {c["notable"] for c in manifest["cities"] if c.get("notable")}
    files = {manifest["vocab"]} | notable | {manifest[k] for k in ("notable", "state") if manifest.get(k)}
    return {block_name(b[0], b[2]) for b in manifest["blocks"]} | files


def dumps(manifest: dict) -> bytes:
    return json.dumps(manifest, separators=(",", ":"), ensure_ascii=False).encode()


# ---------------------------------------------------------------------------
# Publish
# ---------------------------------------------------------------------------


def snapshot_inputs(cities: list[dict], bucket: Bucket | None) -> dict[str, int | None]:
    """Each projection's generation at the start of the run; None = never published."""
    urls = {c["code"]: projection_url(c["code"]) for c in cities}
    if bucket is None:
        return {code: head_generation(url) for code, url in urls.items()}
    listed = bucket.listing(TREES_BASE.removeprefix(f"{PUBLIC_HOST}/{BUCKET}/") + "/")
    return {
        code: (listed.get(url.removeprefix(f"{PUBLIC_HOST}/{BUCKET}/")) or {}).get("generation")
        for code, url in urls.items()
    }


def stale_objects(listed: dict[str, dict], keep: set[str], now: datetime) -> list[str]:
    """Blocks, vocabularies, notable files and fingerprints no kept manifest names, old enough to delete."""
    cutoff = now - timedelta(days=RETAIN_DAYS)
    stale = []
    for name, meta in listed.items():
        relative = name.removeprefix(f"{PREFIX}/")
        if not relative.startswith(("blocks/", "vocab-", "notable-", "state-")) or not relative.endswith(".parquet"):
            continue
        if relative not in keep and meta["modified"] < cutoff:
            stale.append(name)
    return sorted(stale)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="build and validate, never upload or delete")
    parser.add_argument("--output-dir", type=Path, help="keep the built files here (the layout under world/v1/)")
    parser.add_argument("--inputs-dir", type=Path,
                        help="read {code}_tree_browser_v2.parquet from this directory instead of the bucket")
    parser.add_argument("--full", action="store_true", help="rebuild every block, not only those whose trees changed")
    parser.add_argument("--force", action="store_true", help="publish a candidate the kept-ratio guard refuses")
    args = parser.parse_args(argv)

    started = now_iso()
    report = Report()
    client = HmacClient.from_env()
    if client is None and not args.dry_run:
        raise PublishError("GOOGLE_HMAC_KEY / GOOGLE_HMAC_SECRET are not set")
    bucket = Bucket(client) if client else None

    cities = [*load_cities(), NO_CITY]
    listed = bucket.listing(f"{PREFIX}/") if bucket else {}
    live, live_generation = read_live(bucket, listed)
    log(f"live manifest: generation {live_generation or 'none'}"
        + (f", {live['trees']:,} trees in {len(live['blocks']):,} blocks" if live else ""))

    if args.inputs_dir:
        inputs: dict[str, int | None] = {}
        sources = {}
        for city in cities:
            path = args.inputs_dir / f"{city['code'].lower()}_tree_browser_v{DATA_VERSION}.parquet"
            if path.exists():
                sources[city["code"]] = path.as_posix()
    else:
        inputs = snapshot_inputs(cities, bucket)
        sources = {code: pinned(projection_url(code), generation) for code, generation in inputs.items() if generation}
    pending = [c["code"] for c in cities if c["code"] not in sources]
    if pending:
        log(f"no projection yet for {pending}; they join the world once theirs is published")

    with tempfile.TemporaryDirectory(prefix="world-blocks-") as tmp:
        workdir = Path(tmp)
        out = args.output_dir or workdir / "out"
        out.mkdir(parents=True, exist_ok=True)
        con = connect(workdir)
        report.facts["memory_limit"], report.facts["threads"] = con.execute(
            "SELECT current_setting('memory_limit'), current_setting('threads')").fetchone()

        def reread_live(code: str, *, record: bool = False) -> str:
            # The city was republished after the listing: read the live generation.
            url = projection_url(code)
            generation = head_generation(url)
            if generation is None:
                raise PublishError(f"{code}: {url} was deleted during the run")
            log(f"{code}: generation {inputs[code]} was replaced during the run; reading {generation}")
            if record:
                inputs[code] = generation
            return pinned(url, generation)

        repin = None if args.inputs_dir else partial(reread_live, record=True)
        reason = "--full" if args.full else "--inputs-dir" if args.inputs_dir else full_reason(live)
        if not reason and bucket and any(f"{PREFIX}/{name}" not in listed for name in referenced(live)):
            reason = "a file the live manifest names is missing"
        built = None
        if not reason:
            built = build_changed(con, out, sources, inputs, live, lambda name: f"{PUBLIC_HOST}/{BUCKET}/{PREFIX}/{name}",
                                  repin, reread_live, report)
            if built is None:
                reason = f"{report.facts['share_loaded']:.0%} of the trees are in or around changed blocks"
        if built is None:
            log(f"full rebuild: {reason}")
            built = build_all(con, out, sources, repin, report)
        report.facts["full"] = reason
        con.close()

        blocks = built.blocks
        manifest = build_manifest(cities, blocks, built.vocab, built.notable, inputs, started, built.state,
                                  started if reason else live["build"]["full_at"])
        validate(manifest, live, force=args.force)
        body = dumps(manifest)
        (out / "manifest.json").write_bytes(body)
        report.facts |= {"trees": manifest["trees"], "blocks": len(blocks)}
        log(
            f"candidate: {manifest['trees']:,} trees in {len(blocks):,} blocks from {len(manifest['cities'])} cities, "
            f"{report.facts['blocks_rebuilt']:,} blocks rebuilt "
            f"({sum(p.stat().st_size for p in (out / 'blocks').iterdir()) / 1e6:.0f} MB), "
            f"notable files for {len(built.notable)} cities, manifest {len(body):,} bytes"
        )

        public_url = f"{PUBLIC_HOST}/{BUCKET}/{MANIFEST}"
        if live is not None and content_of(live) == content_of(manifest):
            log(f"unchanged since {live['generated_at']}; not uploading")
        elif args.dry_run or bucket is None:
            log("dry run: not uploading")
            return 0
        else:
            wanted = sorted(referenced(manifest))
            new = [name for name in wanted if f"{PREFIX}/{name}" not in listed]

            def upload(name: str) -> None:
                bucket.put(f"{PREFIX}/{name}", (out / name).read_bytes(),
                           content_type="application/vnd.apache.parquet", cache_control=IMMUTABLE_CACHE_CONTROL)

            with report.step("upload"), ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(upload, new))
            report.facts["files_uploaded"] = len(new)
            log(f"uploaded {len(new):,} of {len(wanted):,} files; the rest were already published")
            generation = bucket.put(MANIFEST, body, content_type="application/json",
                                    cache_control=MANIFEST_CACHE_CONTROL, if_generation_match=live_generation)
            log(f"published gs://{BUCKET}/{MANIFEST} generation {generation} (replaced {live_generation or 'nothing'})")

            # After the commit: the new manifest and the one it replaced stay whole.
            stale = stale_objects(listed, referenced(manifest) | referenced(live), datetime.now(timezone.utc))
            for name in stale:
                bucket.delete(name, listed[name]["generation"])
            if stale:
                log(f"deleted {len(stale):,} files no manifest has named for {RETAIN_DAYS} days")
        print(f"::trilogy-output name=world_build kind=json value={json.dumps(report.facts | {'seconds': report.seconds})}", flush=True)
        print(f"::trilogy-output name=world_manifest kind=link value={public_url}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PublishError as exc:
        print(f"[world-blocks] not published: {exc}", file=sys.stderr)
        raise SystemExit(1)

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580", "duckdb>=2"]
#
# [tool.trilogy]
# contract = 2
# ///

"""One world tile's trees, for its model (docs/WORLD_TILES.md).

    file `../tile_trees.py`('z11_1171_1566|USMGC,USPGC|USWAS')

The argument names the tile, the cities whose source files touch it and the
canopy tables that do (tools/sync_tiles.py writes it). The work is
shared/tile_build.py: the source rows inside the tile, the staged
predictions no source tree absorbs, a LIDAR height for every row, and the
trees on Wikipedia's list of individual trees.

The staged predictions are read by range and pinned to one generation, so a
file replaced halfway through a read is an error instead of two runs mixed. A
tile with no staged file has no predictions.
"""

import os
import sys
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import requests
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent))
from shared.boundary import RangedFile  # noqa: E402
from shared.ingest import staging_url  # noqa: E402
from shared.tile_build import (  # noqa: E402
    Tally,
    TileInputs,
    canopy_url,
    last_modified,
    prediction_rows,
    prediction_table,
    settle,
    source_url,
    staged_notables,
    staged_tile_name,
)
from shared.world_tiles import parse_tile, tile_bounds  # noqa: E402

# Staged rows turned into Python records at a time.
BATCH_ROWS = 100_000
# DuckDB's share of the container: the rest holds the Arrow tables, the
# interpreter and the result handed back to Trilogy.
DUCKDB_SHARE = 0.5


def memory_limit() -> str:
    """DuckDB's memory limit. It sizes itself to the host, not the container,
    so it is read from the container's cgroup (v2, then v1); `TILE_MEMORY_LIMIT`
    overrides it, and 3 GB is the floor guess with neither."""
    if os.environ.get("TILE_MEMORY_LIMIT"):
        return os.environ["TILE_MEMORY_LIMIT"]
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            raw = Path(path).read_text().strip()
        except OSError:
            continue
        if raw.isdigit() and int(raw) < 1 << 50:
            return f"{max(256, int(int(raw) * DUCKDB_SHARE) >> 20)}MB"
    return "3GB"


def staged_predictions(inputs: TileInputs, tally: Tally) -> pa.Table:
    """The tile's staged predictions as canonical rows; none without a file.
    `PREDICTED_STAGING_URL` overrides where they are read from (`{tile}` is
    substituted; a local path works)."""
    template = os.environ.get("PREDICTED_STAGING_URL")
    location = template.replace("{tile}", inputs.name) if template else staging_url(staged_tile_name(inputs.name))
    if location.startswith(("http://", "https://")):
        response = requests.head(location, timeout=120)
        if response.status_code == 404:
            return prediction_table([])
        response.raise_for_status()
        generation = response.headers.get("x-goog-generation")
        published = last_modified(location)
        staged = pq.ParquetFile(RangedFile(f"{location}?generation={generation}" if generation else location),
                                pre_buffer=True)
    else:
        path = Path(location)
        if not path.exists():
            return prediction_table([])
        from datetime import datetime, timezone

        published = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        staged = pq.ParquetFile(path)
    bounds = tile_bounds(*parse_tile(inputs.name))
    seen: set[str] = set()
    # One Arrow table a batch: the Python records of a 2.9M-row tile would
    # not fit the container at once.
    tables = [
        prediction_table(prediction_rows(batch.to_pylist(), inputs.sources, bounds, published, tally, seen))
        for batch in staged.iter_batches(batch_size=BATCH_ROWS)
    ]
    return pa.concat_tables(tables) if tables else prediction_table([])


def tile_trees(args: tuple[str, ...]) -> pa.Table:
    import duckdb

    inputs = TileInputs.parse(args[0])
    x, y = parse_tile(inputs.name)
    tally = Tally.new()
    predictions = staged_predictions(inputs, tally)
    sources = [u for u in (source_url(c) for c in inputs.sources) if last_modified(u) is not None]
    canopy = [u for u in (canopy_url(c) for c in inputs.canopy) if last_modified(u) is not None]
    notables = staged_notables(x, y)
    for code in inputs.sources:
        if source_url(code) not in sources:
            print(f"Tile {inputs.name}: {code} has published no source file yet", file=sys.stderr)
    with tempfile.TemporaryDirectory() as work:
        con = duckdb.connect(str(Path(work) / "tile.duckdb"))
        con.execute("INSTALL httpfs; LOAD httpfs;")
        con.execute(f"SET temp_directory = '{(Path(work) / 'tmp').as_posix()}'")
        con.execute(f"SET memory_limit = '{memory_limit()}'")
        table, counts = settle(con, x, y, sources, predictions, canopy, notables, inputs.sources)
        con.close()
    tally.report(inputs.name)
    print(f"Tile {inputs.name}: " + ", ".join(f"{k} {v:,}" for k, v in counts.items()), file=sys.stderr)
    return table


if __name__ == "__main__":
    raise SystemExit(run(tile_trees))

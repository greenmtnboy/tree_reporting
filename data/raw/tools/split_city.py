#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb<2", "shapely", "numpy"]
# ///
"""Choose a city's bands: whole rows of the map's z12 blocks, from its tree counts.

    cd data/raw && uv run tools/split_city.py USPGC                 # its published parquet
    cd data/raw && uv run tools/split_city.py USBCO --staged FILE   # a prediction file not yet published
    ... --max-rows 3500000 --write

Counts the city's trees in each z12 block row and groups the rows north to
south, a band closing before the row that would take it past `--max-rows`.
`--staged` counts a staged prediction file (a run that covers ground, not a
city) clipped to the city's boundary, for a city whose new predictions are
not published yet; leave headroom for its other sources. `--write` puts the
result in the manifest as `block_rows`; then run tools/sync_cities.py.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

RAW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from city_manifest import BLOCK_ZOOM, MANIFEST  # noqa: E402

TREES = "https://storage.googleapis.com/trilogy_public_models/duckdb/trees"


def row_counts(code: str, staged: str | None) -> Counter[int]:
    import duckdb
    import numpy as np

    n = 2 ** BLOCK_ZOOM
    lat = "least(greatest(latitude::double, -85.05112878), 85.05112878)"
    row = f"least({n - 1}, greatest(0, floor((1 - ln(tan(radians({lat})) + 1 / cos(radians({lat}))) / pi()) / 2 * {n})))::int"
    con = duckdb.connect()
    if staged is None:
        source = f"'{TREES}/{code.lower()}_tree_info_v2.parquet'"
        return Counter(dict(con.sql(f"select {row}, count(*) from {source} where latitude is not null group by 1").fetchall()))
    import shapely
    from shapely.geometry import shape

    doc = json.loads((RAW / "boundaries" / f"{code.lower()}.json").read_text(encoding="utf-8"))
    area = shape((doc["features"][0] if "features" in doc else doc)["geometry"]).buffer(0)
    shapely.prepare(area)
    west, south, east, north = area.bounds
    counts: Counter[int] = Counter()
    query = con.sql(f"select latitude::double, longitude::double, {row} from '{staged}' "
                    f"where latitude between {south} and {north} and longitude between {west} and {east}")
    while batch := query.fetchmany(1_000_000):
        y, x, rows = (np.array(c) for c in zip(*batch))
        inside = shapely.contains_xy(area, x, y)
        counts.update(Counter(rows[inside].tolist()))
    return counts


def split(counts: Counter[int], max_rows: int) -> list[int]:
    """The first row of every band after the first, north (low y) to south."""
    starts, total = [], 0
    for y in sorted(counts):
        if counts[y] > max_rows:
            raise SystemExit(f"block row {y} alone holds {counts[y]:,} trees, more than --max-rows")
        if total and total + counts[y] > max_rows:
            starts.append(y)
            total = 0
        total += counts[y]
    return starts


def write(code: str, rows: list[int]) -> None:
    path = RAW / code.lower() / MANIFEST
    text = path.read_text(encoding="utf-8")
    line = f"block_rows = {rows}\n" if rows else ""
    text, n = re.subn(r"(?m)^block_rows = \[.*\]\n", line, text)
    if not n and rows:
        text, n = re.subn(r"(?m)^(dedup_cell_metres = .*\n)", rf"\g<1>{line}", text)
    if not n and rows:
        raise SystemExit(f"{path}: found nowhere to write block_rows")
    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("code")
    parser.add_argument("--staged", help="a staged prediction parquet to count instead of the published city")
    parser.add_argument("--max-rows", type=int, default=4_000_000)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    code = args.code.upper()
    counts = row_counts(code, args.staged)
    rows = split(counts, args.max_rows)
    bands, edges = [], [min(counts), *rows, max(counts) + 1]
    for top, bottom in zip(edges, edges[1:]):
        bands.append(sum(c for y, c in counts.items() if top <= y < bottom))
    print(f"{code}: {sum(counts.values()):,} trees over z12 rows {min(counts)}-{max(counts)}; "
          f"block_rows = {rows}; bands of {', '.join(f'{b:,}' for b in bands)}")
    if args.write:
        write(code, rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

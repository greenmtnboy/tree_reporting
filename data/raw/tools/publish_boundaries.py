#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow"]
# ///
"""Publish data/raw/boundaries/*.json as the parquets a worker reads, one per country.

    cd data/raw && uv run tools/publish_boundaries.py            # report
    cd data/raw && uv run tools/publish_boundaries.py --publish  # upload, then
                                                                 # name them in shared/boundary.py

The boundary files are the source and stay in git, but they never reach a
worker: the cloud sync caps its body, and every town's polygon is tens of
kilobytes (`[cloud] exclude` in trilogy.toml).  This writes one parquet per
country, named by its files' content hash (`boundary_digest`), uploads the
ones shared/boundary.py does not name yet beside the other reference tables
with `gcloud storage cp`, and only then rewrites `BOUNDARY_PARQUETS` there.
Content-addressed, so an upload never replaces what a running job reads, a
country whose files did not change is not uploaded again, and a model or job
needs no change.

Run it after adding or changing a boundary file; the offline tests fail until
`BOUNDARY_PARQUETS` is what the files say.

The layout is for one reader, shared/boundary.py, which wants one city's
polygon over HTTP: **a row group is one city**, so the polygon is one ranged
read, and the columns are only `city` (its statistics are the index) and
`geometry` (the GeoJSON geometry; DuckDB reads it with ST_GeomFromGeoJSON),
because every column of every row group is a line of the footer each reader
downloads.  Where the lines came from is in the file's key-value metadata,
and per city in the boundary files.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

RAW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW))

from shared.boundary import (  # noqa: E402
    BOUNDARY_PARQUETS,
    BOUNDARY_PUBLIC_PREFIX,
    FOOTER_BYTES,
    Boundary,
    boundary_feature,
    boundary_files_by_country,
    published_boundary_parquets,
    rings_of,
)

PUBLISHED_PREFIX = "gs://trilogy_public_models/duckdb/trees/reference"
BOUNDARY_MODULE = RAW / "shared" / "boundary.py"


def write_country(files: list[Path], path: Path) -> None:
    """One country's parquet, a row group per city."""
    features = {file.stem.upper(): boundary_feature(file) for file in files}
    sources = sorted({(f.get("properties") or {}).get("source") or "" for f in features.values()} - {""})
    schema = pa.schema([("city", pa.string()), ("geometry", pa.string())])
    with pq.ParquetWriter(
        path, schema, version="2.6", data_page_version="2.0",
        compression="zstd", compression_level=19,
        use_dictionary=False,  # every value is distinct
        write_statistics=["city"], store_schema=False,
    ) as writer:
        for city, feature in features.items():
            Boundary(rings_of(feature["geometry"]))  # refuses a polygon no worker could read
            geometry = json.dumps(feature["geometry"], separators=(",", ":"))
            writer.write_table(pa.table({"city": [city], "geometry": [geometry]}, schema=schema))
        writer.add_key_value_metadata({"source": "; ".join(sources)})
    footer = pq.read_metadata(path).serialized_size + 8  # its length and the magic
    if footer > FOOTER_BYTES:
        raise SystemExit(f"{path.name}: footer is {footer:,} bytes; raise FOOTER_BYTES in shared/boundary.py")


def module_block(parquets: dict[str, tuple[str, str]]) -> str:
    lines = ["BOUNDARY_PARQUETS: dict[str, tuple[str, str]] = {"]
    for country, (name, codes) in parquets.items():
        lines += [f'    "{country}": (', f'        "{name}",']
        words = codes.split()
        rows = [" ".join(words[i : i + 14]) for i in range(0, len(words), 14)]
        lines += [f'        "{row} "' for row in rows[:-1]] + [f'        "{rows[-1]}",', "    ),"]
    return "\n".join([*lines, "}"]) + "\n"


def name_in_module(parquets: dict[str, tuple[str, str]]) -> None:
    text = BOUNDARY_MODULE.read_text(encoding="utf-8")
    updated, n = re.subn(
        r"(?<=^# publish_boundaries:begin\n).*?(?=^# publish_boundaries:end$)",
        lambda _: module_block(parquets), text, flags=re.M | re.S,
    )
    if n != 1:
        raise SystemExit("the publish_boundaries region was not found exactly once in shared/boundary.py")
    BOUNDARY_MODULE.write_text(updated, encoding="utf-8", newline="\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--publish", action="store_true", help="upload what changed and name it in shared/boundary.py")
    args = ap.parse_args()

    parquets = published_boundary_parquets()
    if not parquets:
        raise SystemExit("no boundary files in data/raw/boundaries/")
    changed = [country for country in parquets if parquets[country] != BOUNDARY_PARQUETS.get(country)]
    for country, (name, codes) in parquets.items():
        print(f"{country}: {len(codes.split())} boundaries -> {name}{' (new)' if country in changed else ''}")
    if parquets == BOUNDARY_PARQUETS:
        print("shared/boundary.py already names them")
        return 0
    if not args.publish:
        print("shared/boundary.py is out of date; run with --publish")
        return 1

    files = boundary_files_by_country()
    with tempfile.TemporaryDirectory() as tmp:
        for country in changed:
            name, _ = parquets[country]
            local = Path(tmp) / name
            write_country(files[country], local)
            subprocess.run(
                ["gcloud", "storage", "cp", str(local), f"{PUBLISHED_PREFIX}/{name}"],
                check=True, shell=sys.platform == "win32",
            )
            print(f"published {BOUNDARY_PUBLIC_PREFIX}/{name} ({local.stat().st_size:,} bytes)")
    name_in_module(parquets)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

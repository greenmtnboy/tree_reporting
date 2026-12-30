#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["google-cloud-storage", "pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Stage a downloaded release of Bengaluru's tree census for its ingest.

    cd data/raw && uv run tools/stage_bengaluru_census.py ~/Downloads/census.zip            # report
    cd data/raw && uv run tools/stage_bengaluru_census.py ~/Downloads/census.zip --publish  # upload

data.opencity.in shows scripts a browser challenge, so download the newest
release by hand from https://data.opencity.in/dataset/bengaluru-tree-census-data
(a zip holding one .geojson).  This writes its rows as
`staging/inblr_census_staging.parquet`, the only copy the ingest reads; the
upload is what makes the city stale.  It runs the ingest's own mapping first,
so read the counts it prints before publishing.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zipfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

RAW = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAW), str(RAW / "inblr")]

from bengaluru_tree_info import STAGED, build_table  # noqa: E402
from shared.ingest import upload_staging, validate_coordinates  # noqa: E402

FIELDS = {"KGISTreeID", "TreeName", "WardNumber"}


def read_release(path: Path) -> pa.Table:
    """The release's points; raises when it is not the shape the ingest maps."""
    with zipfile.ZipFile(path) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(".geojson")]
        if len(names) != 1:
            raise SystemExit(f"{path.name}: expected one .geojson, found {names}")
        with archive.open(names[0]) as body:
            features = json.load(body)["features"]
    if not features:
        raise SystemExit(f"{path.name}: no features")
    missing = FIELDS - features[0]["properties"].keys()
    if missing:
        raise SystemExit(f"{path.name}: no {sorted(missing)} field; the release changed shape")
    points = [(f.get("geometry") or {}).get("coordinates") or (None, None) for f in features]
    text = {field: [f["properties"].get(field) for f in features] for field in FIELDS}
    text = {field: [None if v is None else str(v) for v in values] for field, values in text.items()}
    return pa.table({
        "kgis_tree_id": pa.array(text["KGISTreeID"], type=pa.string()),
        "tree_name": pa.array(text["TreeName"], type=pa.string()),
        "ward_number": pa.array(text["WardNumber"], type=pa.string()),
        "longitude": pa.array([p[0] for p in points], type=pa.float64()),
        "latitude": pa.array([p[1] for p in points], type=pa.float64()),
    })


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("release", type=Path, help="the downloaded zip")
    parser.add_argument("--publish", action="store_true", help="upload the staged copy")
    args = parser.parse_args()
    census = read_release(args.release)
    trees = validate_coordinates(build_table(census), city="Bengaluru", city_code="INBLR")
    print(f"{census.num_rows:,} rows in the release, {trees.num_rows:,} trees after the ingest's rules")
    if args.publish:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / STAGED
            pq.write_table(census, path, compression="zstd")
            upload_staging(path, STAGED)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

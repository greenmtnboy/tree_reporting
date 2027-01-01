#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["google-cloud-storage", "pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Stage a downloaded copy of Pune's 2019 tree census for its ingest.

    cd data/raw && uv run tools/stage_pune_census.py ~/Downloads/pune            # report
    cd data/raw && uv run tools/stage_pune_census.py ~/Downloads/pune --publish  # upload

data.opencity.in shows scripts a browser challenge, so download every CSV part
by hand from https://data.opencity.in/dataset/pune-tree-census-2019 into one
folder (names do not matter).  This writes them as
`staging/inpnq_census_staging.parquet`, the only copy the ingest reads; the
upload is what makes the city stale.  It runs the ingest's own mapping first,
so read the counts it prints before publishing.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pv
import pyarrow.parquet as pq

RAW = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(RAW), str(RAW / "inpnq")]

from pune_tree_info import STAGED, build_table  # noqa: E402
from shared.ingest import enforce_tree_schema, upload_staging, validate_coordinates  # noqa: E402

TEXT = ("id", "geom", "botanical_name", "common_name", "condition")
NUMBERS = ("girth_cm", "height_m", "canopy_dia_m")
POINT = r"^POINT \((?P<lon>-?[0-9.]+) (?P<lat>-?[0-9.]+)\)$"


def read_part(path: Path) -> pa.Table:
    """One CSV part; raises when it has not the columns the ingest maps."""
    return pv.read_csv(
        path,
        # Names and roads hold line breaks inside their quotes.
        parse_options=pv.ParseOptions(newlines_in_values=True),
        convert_options=pv.ConvertOptions(
            include_columns=[*TEXT, *NUMBERS],
            column_types={**dict.fromkeys(TEXT, pa.string()), **dict.fromkeys(NUMBERS, pa.float64())},
            strings_can_be_null=True,
            null_values=[""],
        ),
    )


def read_release(folder: Path) -> pa.Table:
    """The census's trees from every part in *folder*, each once."""
    parts = sorted(folder.glob("*.csv"))
    if not parts:
        raise SystemExit(f"{folder}: no .csv parts")
    rows = pa.concat_tables([read_part(p) for p in parts])
    # The release carries one line that is only a feature id.
    census = rows.filter(pc.is_valid(rows["geom"]))
    point = pc.extract_regex(census["geom"], POINT)
    unread = point.null_count
    if unread:
        raise SystemExit(f"{unread} geometries are not a POINT; the release changed shape")
    ids = census["id"].cast(pa.int64())
    repeated = len(ids) - pc.count_distinct(ids).as_py()
    if repeated:
        raise SystemExit(f"{repeated} repeated id(s); is a part in the folder twice?")
    print(f"{len(parts)} part(s), {rows.num_rows:,} rows, {rows.num_rows - census.num_rows} with no tree", file=sys.stderr)
    return pa.table({
        "id": ids,
        "longitude": pc.struct_field(point, "lon").cast(pa.float64()),
        "latitude": pc.struct_field(point, "lat").cast(pa.float64()),
        **{name: census[name] for name in ("botanical_name", "common_name", "condition", *NUMBERS)},
    }).sort_by("id")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, help="the folder of downloaded CSV parts")
    parser.add_argument("--publish", action="store_true", help="upload the staged copy")
    parser.add_argument("--trees", type=Path, help="also write the ingest's output here, to calibrate against")
    args = parser.parse_args()
    census = read_release(args.folder)
    trees = validate_coordinates(build_table(census), city="Pune", city_code="INPNQ")
    trees = enforce_tree_schema(trees, city="Pune", data_source="PUNE_OPENDATA")
    print(f"{census.num_rows:,} trees in the census, {trees.num_rows:,} after the ingest's rules")
    if args.trees:
        pq.write_table(trees, args.trees)
    if args.publish:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / STAGED
            pq.write_table(census, path, compression="zstd")
            upload_staging(path, STAGED)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

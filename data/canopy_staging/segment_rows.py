#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb", "numpy", "pyarrow", "pyproj", "pytrilogy>=0.3.580", "requests"]
# ///
"""Every owner's segment table, as one datasource script.

Each `{code}_lidar_segment_staging.preql` declares this file with
`where city = '{CODE}'`, pushed down as `--filter city={CODE}`.  The build is
raw/shared/canopy.py's `build_segment_table`: the owner's published segment
layers read from their portals, and its point-cloud surveys' segments grown
from their staged canopy height batches.

    cd data && trilogy refresh canopy_staging/uswas_lidar_segment_staging.preql
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import Filter, run

sys.path.insert(0, str(Path(__file__).parent.parent / "raw"))
from shared.canopy import build_segment_table, canopy_owners  # noqa: E402
from shared.ingest import required_city  # noqa: E402


def segment_rows(filters: tuple[Filter, ...] = ()) -> pa.Table:
    code = required_city(filters, "segment_rows.py", canopy_owners(),
                         "add a survey to CANOPY_LAYERS or POINT_CLOUD_SURVEYS in raw/shared/canopy.py")
    return build_segment_table(code)


if __name__ == "__main__":
    raise SystemExit(run(segment_rows))

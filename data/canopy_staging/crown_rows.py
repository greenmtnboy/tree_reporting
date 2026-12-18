#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb", "numpy", "pyarrow", "pyproj", "pytrilogy>=0.3.580", "requests"]
# ///
"""Every owner's crown table, as one datasource script.

Each `{code}_crown_staging.preql` declares this file with
`where city = '{CODE}'`, pushed down as `--filter city={CODE}`.  The build is
raw/shared/canopy.py's `build_crown_table`: the owner's published crown
layers read from their portals, and its point-cloud surveys' crowns grown
from their staged canopy height batches.

    cd data && trilogy refresh canopy_staging/uswas_crown_staging.preql
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import Filter, run

sys.path.insert(0, str(Path(__file__).parent.parent / "raw"))
from shared.canopy import build_crown_table, canopy_owners  # noqa: E402
from shared.ingest import required_city  # noqa: E402


def crown_rows(filters: tuple[Filter, ...] = ()) -> pa.Table:
    code = required_city(filters, "crown_rows.py", canopy_owners(),
                         "add a survey to CANOPY_LAYERS or POINT_CLOUD_SURVEYS in raw/shared/canopy.py")
    return build_crown_table(code)


if __name__ == "__main__":
    raise SystemExit(run(crown_rows))

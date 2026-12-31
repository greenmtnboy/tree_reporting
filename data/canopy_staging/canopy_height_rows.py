#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb<2", "numpy", "pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Every city's LIDAR canopy-height lookup, as one datasource script.

Each `{code}_canopy_staging.preql` declares this file with
`where city = '{CODE}'`, which Trilogy pushes down as `--filter city={CODE}`;
that is how the script knows which city to build, and it refuses to run
without one.  The build lives in raw/shared/canopy.py: the owner's staged
segment table (`lidar-segments-{code}`), its lookup surveys rasterised onto the grid.

    cd data && trilogy refresh canopy_staging/usbos_canopy_staging.preql
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import Filter, run

sys.path.insert(0, str(Path(__file__).parent.parent / "raw"))
from shared.canopy import build_height_table, canopy_owners  # noqa: E402
from shared.ingest import required_city  # noqa: E402


def canopy_height_rows(filters: tuple[Filter, ...] = ()) -> pa.Table:
    code = required_city(filters, "canopy_height_rows.py", canopy_owners(),
                         "add a survey to CANOPY_LAYERS or POINT_CLOUD_SURVEYS in raw/shared/canopy.py")
    return build_height_table(code)


if __name__ == "__main__":
    raise SystemExit(run(canopy_height_rows))

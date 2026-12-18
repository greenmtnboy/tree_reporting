#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb", "lazrs>=0.8", "numpy", "pyarrow", "pyproj", "pytrilogy>=0.3.580", "requests", "shapely>=2.1"]
# ///
"""One batch of a point-cloud survey's tiles, as canopy height cells.

Each `lidar/{survey}_chm_{nn}.preql` declares this file with the survey and
the batch as static arguments (`file `../lidar_chm.py`('NL_AHN5_2023', 3)`);
tools/sync_canopy.py writes them.  The tiles are downloaded one at a time,
reduced to 0.5 m cells and deleted (raw/shared/point_clouds.py), so the
worker's disk holds one tile at once.

    cd data && trilogy refresh canopy_staging/lidar/nl_ahn5_2023_chm_00.preql
"""

import sys
import tempfile
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent / "raw"))
from shared.canopy import POINT_CLOUD_SURVEYS  # noqa: E402
from shared.point_clouds import batch_chm  # noqa: E402


def lidar_chm(args: tuple[str, ...]) -> pa.Table:
    if len(args) != 2 or args[0] not in POINT_CLOUD_SURVEYS:
        raise ValueError(f"lidar_chm.py takes a survey ({', '.join(POINT_CLOUD_SURVEYS)}) and a batch, not {args}")
    with tempfile.TemporaryDirectory() as tmp:
        return batch_chm(POINT_CLOUD_SURVEYS[args[0]], int(args[1]), Path(tmp))


if __name__ == "__main__":
    raise SystemExit(run(lidar_chm))

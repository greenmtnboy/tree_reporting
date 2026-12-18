#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for a point-cloud survey's canopy height batches: its
hand-set LIDAR_STAGED_THROUGH date (raw/shared/canopy.py), the survey named
by the static argument, so bumping one survey re-stages only its own tiles.

    file `../lidar_staged_through.py`('NL_AHN5_2023');
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent / "raw"))
from shared.canopy import LIDAR_STAGED_THROUGH  # noqa: E402
from shared.ingest import freshness_table  # noqa: E402


def lidar_staged_through(args: tuple[str, ...]) -> pa.Table:
    (survey,) = args
    if survey not in LIDAR_STAGED_THROUGH:
        raise ValueError(f"lidar_staged_through.py takes a survey ({', '.join(LIDAR_STAGED_THROUGH)}), not {survey!r}")
    return freshness_table(None, lambda: LIDAR_STAGED_THROUGH[survey], label=f"{survey} point cloud")


if __name__ == "__main__":
    raise SystemExit(run(lidar_staged_through))

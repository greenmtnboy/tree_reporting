#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Neukirchen-Vluyn's landmarks: OpenStreetMap's named historic and heritage sites
inside the town's boundary (ODbL), staged by `tools/osm_landmarks_extract.py
DENKV` and read from `staging/denkv_landmarks_staging.parquet`; never
Overpass at refresh time.  The Ruhr monument register (RVR) covers the Kreis
Wesel but lists no Neukirchen-Vluyn monument.  See shared/osm_landmarks.py."""

import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.osm_landmarks import staged_landmarks  # noqa: E402


def landmarks():
    return staged_landmarks("DENKV")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

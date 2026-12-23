#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Dortmund's landmarks: its listed monuments (Denkmalliste), from the
Regionalverband Ruhr's INSPIRE monument service (Datenlizenz Deutschland
Zero 2.0), 1,518 points when this was written, inside the city's boundary.
See shared/rvr_monuments.py."""

import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.rvr_monuments import monuments_table  # noqa: E402


def landmarks():
    return monuments_table("DEDTM", "dortmund")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

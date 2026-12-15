#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Lac de la Haute-Sûre's landmarks: the state's protected buildings (INPA, national
monuments and the supplementary inventory, CC0) inside the commune, named by
their national address.  See shared/inpa.py."""

import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.inpa import protected_buildings_table


def landmarks():
    return protected_buildings_table("LUSSG", "lac_de_la_haute_sure")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

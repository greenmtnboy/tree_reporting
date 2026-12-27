#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Brasschaat's landmarks: its protected heritage, from the Flemish heritage
register (Gratis open data licentie Vlaanderen).  See shared/onroerend_erfgoed.py."""

import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.onroerend_erfgoed import protected_heritage  # noqa: E402


def landmarks():
    return protected_heritage("BEBRS", "Brasschaat", "brasschaat")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Beveren-Kruibeke-Zwijndrecht's landmarks: its protected heritage, from the Flemish heritage
register (Gratis open data licentie Vlaanderen).  See shared/onroerend_erfgoed.py."""

import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.onroerend_erfgoed import protected_heritage  # noqa: E402


def landmarks():
    return protected_heritage("BEBKZ", "Beveren-Kruibeke-Zwijndrecht", "beveren-kruibeke-zwijndrecht")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

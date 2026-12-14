#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Hardinxveld-Giessendam's landmarks: its named rijksmonumenten (RCE via PDOK, CC BY 4.0),
inside municipality GM0523.  See shared/rce.py."""

import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.rce import rijksmonumenten_table


def landmarks():
    return rijksmonumenten_table("NLHXG", "GM0523", "hardinxveld_giessendam", required=False)


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

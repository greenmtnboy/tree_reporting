#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Palo Alto, California's National Register listings.

The National Register of Historic Places (`shared/nrhp.py`) within
`CITY_BOUNDS["USPAO"]` and with `City = Palo Alto`.  The City's own Historic
Buildings Inventory is not among the layers its ArcGIS organisation or Open
GIS Data site publish, so it is not read.  NPS data is a US federal work.
"""

import sys
from pathlib import Path
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.nrhp import national_register_table  # noqa: E402


def landmarks():
    return national_register_table("USPAO", "Palo Alto", "paloalto")


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

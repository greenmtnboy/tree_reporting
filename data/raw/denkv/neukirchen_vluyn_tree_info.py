#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Neukirchen-Vluyn's municipal trees: the Kreis Wesel's road trees inside the town.

Neukirchen-Vluyn has no tree layer of its own on the KRZN tree WFS, and none was found
elsewhere; the district's register of the trees along its own roads
(`gis:kwes_baum`) is the town's municipal source beside OpenStreetMap, read
from the staged copy the `register-kreiswesel` job publishes and clipped to
the town's line.  `shared/kreis_wesel_trees.py` documents the source, the
columns, the German names and the licence.
"""

import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.kreis_wesel_trees import town_table  # noqa: E402


def tree_info():
    return town_table("DENKV")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

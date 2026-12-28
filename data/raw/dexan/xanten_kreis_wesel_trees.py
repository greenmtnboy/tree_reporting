#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""The Kreis Wesel's road trees inside Xanten, beside the town's own register.

The district keeps the trees along its own roads (`gis:kwes_baum`), which the
town's register does not hold; read from the staged copy the
`register-kreiswesel` job publishes and clipped to the town's line.
`shared/kreis_wesel_trees.py` documents the source, the columns, the German
names and the licence.  A tree both registers record is one cluster in the
dedup (`tree_dedup.preql`).
"""

import sys
from pathlib import Path

from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.kreis_wesel_trees import town_table  # noqa: E402


def tree_info():
    return town_table("DEXAN")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

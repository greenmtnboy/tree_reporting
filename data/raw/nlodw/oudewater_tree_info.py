#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Oudewater's municipal trees, from the register Woerden keeps for both councils.

`shared/woerden_trees.py` documents the source, its columns and its missing
licence. This city's rows are those in its four places: Oudewater,
Snelrewaard, Papekop and Hekendorp.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.woerden_trees import publish_town

if __name__ == "__main__":
    publish_town(city="Oudewater", city_code="NLODW", prefix="oudewater", oudewater=True)

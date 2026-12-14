#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Zwolle's tree layer.

The server publishes no `editingInfo` and the layer no edit-date column, but
its description says it is reloaded from the asset system every weekend.  So
the watermark is the Monday of the current week, read only after the layer has
answered with the columns the ingest reads (`shared.dutch.start_of_week`).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import start_of_week
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer

# Kept in step with `zwolle_tree_info.py`.
LAYER = FeatureLayer(
    "https://gisservices.zwolle.nl/ArcGIS/rest/services/"
    "BOR_groen_wegen/MapServer/2",
    timeout=60,
)
REQUIRED_FIELDS = frozenset({"BEHEEROBJECTOMSCHRIJVING", "BOOMSORTIMENT", "AANLEGJAAR", "DIAMETER", "KROONOMVANG"})

if __name__ == "__main__":
    emit_freshness("NLZWO", lambda: start_of_week(LAYER, REQUIRED_FIELDS))

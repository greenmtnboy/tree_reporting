#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Emmen's protected-tree layer.

The hosted layer's `editingInfo.dataLastEditDate`.  The gemeente reloads it
from the asset system every night, so the city rebuilds on each of its ticks.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `emmen_tree_info.py`.
LAYER = FeatureLayer(
    "https://services3.arcgis.com/YaBq8GMTp0Kh437n/arcgis/rest/services/"
    "bor_groen_bomen_beschermd/FeatureServer/0",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLEMM", lambda: layer_last_edit(LAYER))

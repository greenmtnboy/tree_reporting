#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Buren's tree layer.

The hosted layer's `editingInfo.dataLastEditDate` (2026-04-08 when the city
was wired).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `buren_tree_info.py`.
LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/exjvL212wbSflvaa/arcgis/rest/services/"
    "GV_BOOM_Update_iOS/FeatureServer/88",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLBUR", lambda: layer_last_edit(LAYER))

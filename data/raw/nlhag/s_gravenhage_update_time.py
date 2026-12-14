#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for The Hague's tree layer.

The hosted layer's `editingInfo.dataLastEditDate` (2025-11-18 when the city
was wired).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `s_gravenhage_tree_info.py`.
LAYER = FeatureLayer(
    "https://services7.arcgis.com/b8OtZx5E96LVMxxJ/arcgis/rest/services/"
    "Bomen_nov25/FeatureServer/2",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLHAG", lambda: layer_last_edit(LAYER))

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Alphen aan den Rijn's tree layer.

The hosted layer's `editingInfo.dataLastEditDate` (2026-08-18 when the city
was wired).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `alphen_aan_den_rijn_tree_info.py`.
LAYER = FeatureLayer(
    "https://services6.arcgis.com/J40kr5qRnsaTvT7v/arcgis/rest/services/"
    "Bomen_Alphen_aan_den_Rijn/FeatureServer/0",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLAPN", lambda: layer_last_edit(LAYER))

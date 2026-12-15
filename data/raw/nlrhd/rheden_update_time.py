#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Rheden's tree layer.

The hosted layer's `editingInfo.dataLastEditDate` (2026-04-23 when the city
was wired).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `rheden_tree_info.py`.
LAYER = FeatureLayer(
    "https://services3.arcgis.com/zi6uvGhzrY8amIBi/arcgis/rest/services/"
    "Bomen_Rheden_WSL1/FeatureServer/0",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLRHD", lambda: layer_last_edit(LAYER))

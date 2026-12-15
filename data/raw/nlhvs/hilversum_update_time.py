#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Hilversum's tree layer.

The hosted layer's `editingInfo.dataLastEditDate` (2026-12-07 when the city
was wired); the item describes the layer as updated daily.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `hilversum_tree_info.py`.
LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/YcscSJ1XstO6iVhP/arcgis/rest/services/"
    "Bomen_8b628/FeatureServer/0",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLHVS", lambda: layer_last_edit(LAYER))

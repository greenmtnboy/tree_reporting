#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Haaksbergen's tree layer.

The hosted layer's `editingInfo.dataLastEditDate` (2021-03-28 when the city
was wired).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `haaksbergen_tree_info.py`.
LAYER = FeatureLayer(
    "https://services-eu1.arcgis.com/VF1e0uEUlLqfrvS7/arcgis/rest/services/"
    "Alle_bomen_Haaksbergen/FeatureServer/0",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLHKH", lambda: layer_last_edit(LAYER))

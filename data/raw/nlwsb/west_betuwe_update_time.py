#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for West Betuwe's tree layer.

The hosted layer's `editingInfo.dataLastEditDate` (2023-03-10 when the city
was wired).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `west_betuwe_tree_info.py`.
LAYER = FeatureLayer(
    "https://services3.arcgis.com/rtMkrEGPaJ2WD453/arcgis/rest/services/"
    "Alle_bomen_West_Betuwe_2023/FeatureServer/0",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLWSB", lambda: layer_last_edit(LAYER))

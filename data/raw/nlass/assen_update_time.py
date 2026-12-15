#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Assen's tree inspection layer.

The hosted layer's `editingInfo.dataLastEditDate` (2026-02-19 when the city
was wired).  The municipality publishes a new item per inspection round
("2025-26" is in this one's name), so a later round is a new `LAYER` here and
in the ingest, not an edit of this one; the tree numbers carry over.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer, layer_last_edit

# Kept in step with `assen_tree_info.py`.
LAYER = FeatureLayer(
    "https://services1.arcgis.com/p5QhXC0i0sZjprM1/arcgis/rest/services/"
    "Dataset_VTA_Bomen_2025/FeatureServer/0",
    timeout=60,
)

if __name__ == "__main__":
    emit_freshness("NLASS", lambda: layer_last_edit(LAYER))

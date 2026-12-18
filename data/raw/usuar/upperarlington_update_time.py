#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Upper Arlington's tree inventory.

`Trees_view/FeatureServer/0` is a view over the City's hosted tree layer and
carries the layer's `editingInfo`, so the watermark is its `dataLastEditDate`
(2026-12-18 when the city was wired; staff and the City's contractor edit
the layer most weeks).  A layer that loses `editingInfo` raises (a schema
change); an outage degrades through `emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://services5.arcgis.com/ImL8oyfZuCxsvjaT/arcgis/rest/services/"
    "Trees_view/FeatureServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USUAR", fetch_modified_at)

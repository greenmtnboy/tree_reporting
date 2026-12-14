#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Ventura's tree inventory.

`OpenData_AssetsOther_Trees/FeatureServer/0` is a hosted layer with
`editingInfo`, so the watermark is its `dataLastEditDate` (2026-11-24 when the
city was wired; the City recalculates the whole layer, so a recalculation
moves it whether or not a tree changed).  A layer that loses `editingInfo`
raises (a schema change); an outage degrades through `emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://services.arcgis.com/dBVj4EXO3IdRPOqb/arcgis/rest/services/"
    "OpenData_AssetsOther_Trees/FeatureServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USVEN", fetch_modified_at)

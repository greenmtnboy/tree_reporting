#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Oak Park's tree inventory.

`VOP_Trees_6_2_21_Viewing/FeatureServer/0` is a hosted view with
`editingInfo`, so the watermark is its `dataLastEditDate` (2026-12-18 when
the city was wired; the Forestry Division and Graf Tree Care edit the master
layer as work orders close, and the view carries its edit dates).  A layer
that loses `editingInfo` raises (a schema change); an outage degrades
through `emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://services5.arcgis.com/aymthbPDQOcCnuwg/arcgis/rest/services/"
    "VOP_Trees_6_2_21_Viewing/FeatureServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USOKP", fetch_modified_at)

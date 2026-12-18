#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Camarillo's tree inventory.

`Trees/FeatureServer/0` (owner `camgis`) is a hosted layer with
`editingInfo`, so the watermark is its `dataLastEditDate` (2025-08-28 when
the city was wired).  A layer that loses `editingInfo` raises (a schema
change); an outage degrades through `emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://services3.arcgis.com/EKquOdzev2aNwKyB/arcgis/rest/services/"
    "Trees/FeatureServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USCMO", fetch_modified_at)

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Delft's tree inventory.

The hosted "Bomen in beheer door gemeente Delft" layer publishes
`editingInfo`; its `dataLastEditDate` (2026-12-09 when the city was wired)
moves when the city republishes the layer.  `layer_last_edit` reads it; an
outage degrades through `get_json_with_retry`, and a layer that stops
publishing `editingInfo` raises, because that is a schema change.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://services3.arcgis.com/j07voPd56xoB4c87/arcgis/rest/services/"
    "Bomen%20in%20beheer%20door%20gemeente%20Delft/FeatureServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("NLDLF", fetch_modified_at)

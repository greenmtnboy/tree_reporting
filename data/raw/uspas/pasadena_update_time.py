#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Pasadena's tree inventory.

`Street_ROW_Trees/FeatureServer/0` is a hosted ArcGIS Online layer with
`editingInfo`, so this is the layer's own `dataLastEditDate` via
`layer_last_edit` (2023-03-14 on 2026-11-30).  An outage degrades through
`emit_freshness`; a missing stamp raises.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services/"
    "Street_ROW_Trees/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USPAS", fetch_modified_at)

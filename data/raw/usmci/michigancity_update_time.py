#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Michigan City's tree inventory.

`GLUF_Michigan_City_Trees_for_Public_View_8_19_25/FeatureServer/0` is a
hosted layer with `editingInfo`, so the watermark is its `dataLastEditDate`
(2025-08-20 when the city was wired: the snapshot's publish, unedited since).
A re-survey published as a new dated service does not move it; that needs
the ingest pointed at the new layer.  A layer that loses `editingInfo`
raises (a schema change); an outage degrades through `emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://services8.arcgis.com/01oq2N3cUfdKDUBU/arcgis/rest/services/"
    "GLUF_Michigan_City_Trees_for_Public_View_8_19_25/FeatureServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USMCI", fetch_modified_at)

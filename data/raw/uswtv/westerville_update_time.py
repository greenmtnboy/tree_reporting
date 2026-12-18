#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Westerville's tree inventory.

`Westerville_Trees_(Public)/FeatureServer/1` is a hosted view layer with
`editingInfo`, so the watermark is its `dataLastEditDate` (2026-12-18 when
the city was wired; the City's crews edit the table as they work).  A layer
that loses `editingInfo` raises (a schema change); an outage degrades through
`emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://services.arcgis.com/OrM4sGBhxpl5PoQe/arcgis/rest/services/"
    "Westerville_Trees_(Public)/FeatureServer/1",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USWTV", fetch_modified_at)

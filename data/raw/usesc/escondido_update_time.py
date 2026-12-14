#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Escondido's tree inventory.

`TreeInventory/FeatureServer/0` is an ArcGIS Online hosted layer with
`editingInfo`, so this is its `dataLastEditDate` (2026-06-02 on 2026-11-30):
it moves when the City reloads WCA's export.  The rows' own
`LAST_EDITED_DATE` column is empty and cannot be used.  A layer without
`editingInfo` raises (a schema question); an outage degrades through
`emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://services2.arcgis.com/eJcVbjTyyZIzZ5Ye/arcgis/rest/services/"
    "TreeInventory/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USESC", fetch_modified_at)

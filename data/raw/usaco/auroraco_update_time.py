#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Aurora, Colorado's tree inventory.

The public view `Trees_public_.../FeatureServer/0` publishes `editingInfo`
(its `lastEditDate` follows the Forestry crews' edits to the underlying
layer, 2026-11-30 when wired), so this is `layer_last_edit`.  A missing
stamp raises (a schema question); an outage degrades through
`emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://services3.arcgis.com/0Va1ID99NSrNyyPX/arcgis/rest/services/"
    "Trees_public_d2e03763c35b47d1875d2b413c76fbda/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USACO", fetch_modified_at)

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Milpitas's tree inventory.

The later `editingInfo` stamp of the two layers the ingest reads.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

SERVICES = "https://services8.arcgis.com/OPmRdssd8jj0bT5H/arcgis/rest/services"
LAYERS = (
    FeatureLayer(f"{SERVICES}/Trees West Coast Arborist/FeatureServer/0", timeout=60),
    FeatureLayer(f"{SERVICES}/Trees/FeatureServer/0", timeout=60),
)


def fetch_modified_at() -> datetime:
    return max(layer_last_edit(layer) for layer in LAYERS)


if __name__ == "__main__":
    emit_freshness("USMPT", fetch_modified_at)

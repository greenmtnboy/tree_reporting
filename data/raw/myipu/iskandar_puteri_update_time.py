#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Iskandar Puteri's inventory: the layer's last data edit.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402

LAYER = FeatureLayer(
    "https://services6.arcgis.com/8GJqUgU0VtLv244p/arcgis/rest/services/Inventori_Pokok/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("MYIPU", fetch_modified_at)

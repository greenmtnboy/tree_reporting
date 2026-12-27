#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Hod HaSharon's tree survey: the layer's last data edit.
"""

import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402

LAYER = FeatureLayer(
    "https://services9.arcgis.com/Gj752T1BoB8BUa1n/arcgis/rest/services/"
    + quote("הוד_השרון_סקר_עצים_2023")
    + "/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("ILHOD", fetch_modified_at)

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Aurora, Colorado's landmarks.

The latest of two stamps, so the weekly landmark lane only rebuilds
Aurora's parquet when a register has changed:

* the City's `HistoricLandmarks` layer's `editingInfo.lastEditDate`
  (2024-02-02 when wired);
* the NPS National Register rows inside `CITY_BOUNDS["USACO"]`
  (`shared.nrhp.national_register_modified_at`).
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402

LOCAL = FeatureLayer(
    "https://services3.arcgis.com/0Va1ID99NSrNyyPX/arcgis/rest/services/"
    "HistoricLandmarks/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return max(layer_last_edit(LOCAL), national_register_modified_at("USACO", "Aurora"))


if __name__ == "__main__":
    emit_freshness("USACO", fetch_modified_at, label="USACO landmarks")

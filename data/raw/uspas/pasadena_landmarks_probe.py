#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Pasadena's landmarks.

The latest of two stamps, so the weekly landmark lane only rebuilds
Pasadena's parquet when a register has changed:

* the City's `Pasadena_Historic_Properties` layer, a hosted ArcGIS Online
  layer with `editingInfo` (`layer_last_edit`; 2026-02-02 on 2026-11-30);
* the NPS National Register rows inside `CITY_BOUNDS["USPAS"]`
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
    "https://services2.arcgis.com/zNjnZafDYCAJAbN0/arcgis/rest/services/"
    "Pasadena_Historic_Properties/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return max(layer_last_edit(LOCAL), national_register_modified_at("USPAS", "Pasadena"))


if __name__ == "__main__":
    emit_freshness("USPAS", fetch_modified_at, label="USPAS landmarks")

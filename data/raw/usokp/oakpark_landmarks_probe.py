#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Oak Park's landmarks.

The latest of two stamps, so the weekly landmark lane only rebuilds Oak
Park's parquet when a register has changed:

* the Village's Historic Building Dataset (`OPHR_FGDB_V3_PUBLIC/
  FeatureServer/0`) is a hosted view with `editingInfo`: its
  `dataLastEditDate` (2026-11-23 when the city was wired).  A layer that
  loses `editingInfo` raises (a schema change);
* the NPS National Register rows inside `CITY_BOUNDS["USOKP"]`
  (`shared.nrhp.national_register_modified_at`).
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402

LOCAL = FeatureLayer(
    "https://services5.arcgis.com/aymthbPDQOcCnuwg/arcgis/rest/services/"
    "OPHR_FGDB_V3_PUBLIC/FeatureServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return max(layer_last_edit(LOCAL), national_register_modified_at("USOKP", "Oak Park"))


if __name__ == "__main__":
    emit_freshness("USOKP", fetch_modified_at, label="USOKP landmarks")

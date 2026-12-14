#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Berkeley's landmarks.

The latest of two stamps, so the weekly landmark lane only rebuilds
Berkeley's parquet when a register has changed:

* the City's Historic Resources layer (`Public/Portal_Planning/MapServer/2`
  on gis.cityofberkeley.info): a MapServer layer with no `editingInfo`, no
  edit-date column and no portal item, so `field_max` over `DES_DATE`, the
  designation date -- a new designation moves it (2024-03 on 2026-11-30);
  a correction to an existing row does not, and waits for the next
  designation;
* the NPS National Register rows inside `CITY_BOUNDS["USBRK"]`
  (`shared.nrhp.national_register_modified_at`).
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, field_max  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402

# Kept in step with berkeley_landmarks.py's LOCAL.
LOCAL = FeatureLayer(
    "https://gis.cityofberkeley.info/arcgis3/rest/services/Public/Portal_Planning/MapServer/2"
)


def fetch_modified_at() -> datetime:
    return max(field_max(LOCAL, "DES_DATE"), national_register_modified_at("USBRK", "Berkeley"))


if __name__ == "__main__":
    emit_freshness("USBRK", fetch_modified_at, label="USBRK landmarks")

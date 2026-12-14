#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Berkeley's tree inventory.

`Parks/Trees/MapServer/0` on gis.cityofberkeley.info is a MapServer layer
over the City's enterprise geodatabase and publishes no `editingInfo`, so
this is `field_max` over the inventory's own edit-date column `LASTUPDATE`
(2016-04-27 on 2026-11-30).  A missing statistics row raises (a schema
question); an outage degrades through `emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, field_max  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://gis.cityofberkeley.info/arcgis3/rest/services/Parks/Trees/MapServer/0"
)


def fetch_modified_at() -> datetime:
    return field_max(LAYER, "LASTUPDATE")


if __name__ == "__main__":
    emit_freshness("USBRK", fetch_modified_at)

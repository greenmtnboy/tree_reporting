#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Fremont, California's tree inventory.

`CRM/TreeInventory/MapServer/1` on egis.fremont.gov publishes no
`editingInfo` (a MapServer layer) and no editor-tracking column, so this is
`field_max` over the delivery's own load stamp `RUN_DATE` (2020-11-06 on
2026-11-30, the contractor's delivery date): a reload of the inventory moves
it.  A missing statistics row raises (a schema question); an outage degrades
through `emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, field_max  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://egis.fremont.gov/accela/rest/services/CRM/TreeInventory/MapServer/1"
)


def fetch_modified_at() -> datetime:
    return field_max(LAYER, "RUN_DATE")


if __name__ == "__main__":
    emit_freshness("USFMT", fetch_modified_at)

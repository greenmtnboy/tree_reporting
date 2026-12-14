#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for London, Ontario's tree inventory.

The "Forestry" MapServer layer publishes no `editingInfo`, but each row
carries `LastEditDate` (an inspection or edit) and `CreatedOn` (a new
record), so the watermark is the later of their maxima, two `outStatistics`
queries (`field_max`).  `LastEditDate` read 2026-12-08 on 2026-12-09: the
inventory is edited daily.  A deletion moves neither column; the twice-weekly
schedule and the weekly OSM extract bound how long one goes unseen.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, field_max
from shared.ingest import emit_freshness

LAYER = FeatureLayer(
    "https://maps.london.ca/server/rest/services/OpenData/"
    "OpenData_Environment/MapServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return max(field_max(LAYER, "LastEditDate"), field_max(LAYER, "CreatedOn"))


if __name__ == "__main__":
    emit_freshness("CALDN", fetch_modified_at)

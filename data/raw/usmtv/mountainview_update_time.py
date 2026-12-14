#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Mountain View's tree inventory.

**The layer publishes no edit stamp.**  `Public/Trees/MapServer/0` on
maps.mountainview.gov has no `editingInfo` and no editor-tracking columns
(neither has the `FeatureServer` view of it), and its ArcGIS Online item
(72667718eb9b427d95b6eb55e25c36a7) was last modified in 2019.  Its one date
column is `INSTALLDATE`, which moves when a planting is entered (2025 when
the city was wired) but not with removals, re-measurements or corrections.

So the watermark is **the later of the start of the current week** (Monday
00:00 UTC, as St. Louis Park's and Fareham's are) **and the newest
`INSTALLDATE`** (capped at now): a planting rebuilds the city on the next
tick, anything else within a week, at the cost of one re-read of ~35k rows
(18 pages) a week.

The layer's field list is checked against the columns the ingest reads, and
a layer answering no rows raises: that is the portal changing shape, and it
must not freeze the city silently.  A transport failure degrades to the
epoch through `emit_freshness`.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, feature_count, field_max, layer_metadata  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://maps.mountainview.gov/arcgis/rest/services/Public/Trees/MapServer/0",
    timeout=60,
)

# The columns mountainview_tree_info.py reads.
REQUIRED_FIELDS = frozenset({
    "OBJECTID", "FACILITYID", "NAME", "SPECIES", "Variety", "DIAMETER",
    "Circumference", "INSTALLDATE", "TREEGROUP",
})


def check_layer() -> None:
    fields = {f.get("name") for f in layer_metadata(LAYER).get("fields") or []}
    missing = REQUIRED_FIELDS - fields
    if missing:
        raise RuntimeError(f"{LAYER.base} lacks {sorted(missing)} (has {sorted(fields)})")
    if feature_count(LAYER) <= 0:
        raise RuntimeError(f"{LAYER.base} answers no rows")


def fetch_modified_at() -> datetime:
    check_layer()
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - timedelta(days=today.weekday())
    installed = min(field_max(LAYER, "INSTALLDATE"), now)
    return max(week, installed)


if __name__ == "__main__":
    emit_freshness("USMTV", fetch_modified_at)

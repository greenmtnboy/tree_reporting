#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Beverly Hills's tree inventory.

**The layer publishes no edit stamp.**  `OD/OpenData_BeverlyHillsGeoHub/
FeatureServer/1` on gis.beverlyhills.org has no `editingInfo` (neither has
its MapServer twin nor either service root) and only three columns
(`OBJECTID`, `BOTANICAL`, `COMMON`), none of them a date, so neither
`layer_last_edit` nor `field_max` has anything to read.  Its ArcGIS Online
item (fdf9005441a947a482175f7e5e0f3762) was last modified 2024-06-23, and
that is the catalogue's stamp: the City reloads the layer in place without
touching it.

So the watermark is **the later of the start of the current week** (Monday
00:00 UTC, as Mountain View's, St. Louis Park's and Fareham's are) **and the
item's `modified`**: a re-registered item rebuilds the city on the next
tick, a reload within a week, at the cost of one re-read of ~27k rows (one
page) a week.

The layer's field list is checked against the column the ingest reads, and a
layer answering no rows or an item with no `modified` raises: that is the
portal changing shape, and it must not freeze the city silently.  A
transport failure degrades to the epoch through `emit_freshness`.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import (  # noqa: E402
    FeatureLayer,
    esri_ms_to_datetime,
    feature_count,
    layer_metadata,
)
from shared.ingest import emit_freshness, get_json_with_retry  # noqa: E402

LAYER = FeatureLayer(
    "https://gis.beverlyhills.org/arcgis/rest/services/OD/"
    "OpenData_BeverlyHillsGeoHub/FeatureServer/1",
    timeout=60,
)
ITEM_URL = "https://www.arcgis.com/sharing/rest/content/items/fdf9005441a947a482175f7e5e0f3762"

# The columns beverlyhills_tree_info.py reads.
REQUIRED_FIELDS = frozenset({"OBJECTID", "BOTANICAL"})


def check_layer() -> None:
    fields = {f.get("name") for f in layer_metadata(LAYER).get("fields") or []}
    missing = REQUIRED_FIELDS - fields
    if missing:
        raise RuntimeError(f"{LAYER.base} lacks {sorted(missing)} (has {sorted(fields)})")
    if feature_count(LAYER) <= 0:
        raise RuntimeError(f"{LAYER.base} answers no rows")


def item_modified() -> datetime:
    payload = get_json_with_retry(ITEM_URL, params={"f": "json"}, timeout=60)
    stamp = esri_ms_to_datetime(payload.get("modified"))
    if stamp is None:
        raise RuntimeError(f"no `modified` on ArcGIS item {ITEM_URL}")
    return stamp


def fetch_modified_at() -> datetime:
    check_layer()
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = today - timedelta(days=today.weekday())
    return max(week, min(item_modified(), now))


if __name__ == "__main__":
    emit_freshness("USBVH", fetch_modified_at)

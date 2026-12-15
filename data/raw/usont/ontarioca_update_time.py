#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Ontario, California's street-tree inventory.

`Public_Works_Digital_Twin_MIL1/MapServer/37` on gisportal.ontarioca.gov
publishes no `editingInfo` and has no edit-date column, so this is the later
of two stamps:

* the service's portal item `modified` on the City's ArcGIS Enterprise portal
  (08c5be9f7efb4f9e9245e1b4f433b9b2; 2025-04-15 on 2026-11-30), which moves
  when the service is republished;
* `field_max` over the layer's survey-date column `date_` (2010-04-08), which
  moves if the City loads a re-survey into the same layer.

A missing stamp raises (a schema question); an outage degrades through
`emit_freshness`.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_ms_to_datetime, field_max  # noqa: E402
from shared.ingest import emit_freshness, get_json_with_retry  # noqa: E402

LAYER = FeatureLayer(
    "https://gisportal.ontarioca.gov/server/rest/services/"
    "Public_Works_Digital_Twin_MIL1/MapServer/37"
)
SERVICE_ITEM = "08c5be9f7efb4f9e9245e1b4f433b9b2"
ITEM_URL = f"https://gisportal.ontarioca.gov/portal/sharing/rest/content/items/{SERVICE_ITEM}"


def service_item_modified() -> datetime:
    payload = get_json_with_retry(ITEM_URL, params={"f": "json"}, timeout=60)
    stamp = esri_ms_to_datetime(payload.get("modified"))
    if stamp is None:
        raise RuntimeError(f"no `modified` on Ontario, CA portal item {SERVICE_ITEM}")
    return stamp


def fetch_modified_at() -> datetime:
    return max(service_item_modified(), field_max(LAYER, "date_"))


if __name__ == "__main__":
    emit_freshness("USONT", fetch_modified_at)

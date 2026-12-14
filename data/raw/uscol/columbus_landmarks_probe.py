#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Columbus, OH's landmarks.

The later of the two registers' stamps, so the weekly landmark lane only
rebuilds Columbus's parquet when one of them has changed:

* the Columbus Register layer: a MapServer layer with no `editingInfo` and no
  last-edited column, so the newest `CREATED_DATE` (2022-09-27 when the city
  was wired, CR-82) -- it moves when a property is added to the register,
  which is what the register's edits are -- and, as a backstop for an edit
  to an existing row, its ArcGIS Online item's `modified`;
* the NPS National Register rows inside `CITY_BOUNDS["USCOL"]`: the newest
  `EDIT_DATE` over them (the probe watches the whole box, not only the
  Columbus rows, because a listing whose `City` is corrected into Columbus
  must move it too).
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import (
    FeatureLayer,
    esri_ms_to_datetime,
    field_max,
    iter_features,
)
from shared.ingest import CITY_BOUNDS, emit_freshness, get_json_with_retry

REGISTER = FeatureLayer(
    "https://maps2.columbus.gov/arcgis/rest/services/Schemas/Development/MapServer/0"
)
REGISTER_ITEM = "0f7a15c4cea0418b8162de5a704aeb2b"
ITEM_URL = f"https://www.arcgis.com/sharing/rest/content/items/{REGISTER_ITEM}"

NRHP = "https://mapservices.nps.gov/arcgis/rest/services/cultural_resources/nrhp_locations/MapServer"
NRHP_LAYERS = (FeatureLayer(f"{NRHP}/0"), FeatureLayer(f"{NRHP}/1"))


def register_item_modified() -> datetime:
    payload = get_json_with_retry(ITEM_URL, params={"f": "json"}, timeout=60)
    stamp = esri_ms_to_datetime(payload.get("modified"))
    if stamp is None:
        raise RuntimeError(f"no `modified` on ArcGIS item {REGISTER_ITEM}")
    return stamp


def national_register_last_edit() -> datetime:
    lat_min, lat_max, lon_min, lon_max = CITY_BOUNDS["USCOL"]
    box = {
        "geometry": f"{lon_min},{lat_min},{lon_max},{lat_max}",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
    }
    stamps = [
        esri_ms_to_datetime((feature.get("attributes") or {}).get("EDIT_DATE"))
        for layer in NRHP_LAYERS
        for page in iter_features(layer, out_fields="OBJECTID,EDIT_DATE", extra_params=box)
        for feature in page
    ]
    stamps = [s for s in stamps if s is not None]
    if not stamps:
        raise RuntimeError("no National Register EDIT_DATE inside Columbus's bounds")
    return max(stamps)


def fetch_modified_at() -> datetime:
    return max(
        field_max(REGISTER, "CREATED_DATE"),
        register_item_modified(),
        national_register_last_edit(),
    )


if __name__ == "__main__":
    emit_freshness("USCOL", fetch_modified_at, label="USCOL landmarks")

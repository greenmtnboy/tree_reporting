#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy", "requests"]
# ///
"""Freshness probe for Rotterdam's rijksmonumenten.

The largest `versionid` (an ISO timestamp per register entry) among RCE's
Protected Sites points in the city's box on PDOK, read as one feature sorted
descending: Eindhoven's national stamp (`nlein/eindhoven_landmarks_probe.py`).
The box keeps a mutation elsewhere in the country (the national register
changes daily) from rebuilding Rotterdam.

A missing field raises (the register changed shape); a transport failure
degrades to the epoch through `get_json_with_retry` / `emit_freshness`.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry

RCE_WFS = "https://service.pdok.nl/rce/ps-ch/wfs/v1_0"
BBOX = (51.83, 3.95, 52.01, 4.62)


def fetch_modified_at() -> datetime:
    lat0, lon0, lat1, lon1 = BBOX
    payload = get_json_with_retry(
        RCE_WFS,
        params={
            "service": "WFS",
            "version": "2.0.0",
            "request": "GetFeature",
            "typeNames": "ps-ch:rce_inspire_points",
            "outputFormat": "application/json",
            "srsName": "EPSG:4326",
            "count": 1,
            "sortBy": "versionid DESC",
            "propertyName": "versionid",
            "bbox": f"{lat0},{lon0},{lat1},{lon1},urn:ogc:def:crs:EPSG::4326",
        },
        timeout=60,
    )
    features = payload.get("features") or []
    stamp = (features[0].get("properties") or {}).get("versionid") if features else None
    if not stamp:
        raise RuntimeError("PDOK RCE rce_inspire_points: MAX(versionid) came back empty")
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)


if __name__ == "__main__":
    emit_freshness("NLRTM", fetch_modified_at, label="NLRTM landmarks")

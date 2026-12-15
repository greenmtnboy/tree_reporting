#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Groningen's monument registers (gemeentelijke and rijksmonumenten).

The later of two stamps, each a small read:

* `metadata_modified` of the city's "Monumenten" record as harvested to
  data.overheid.nl (`groningen-monumenten-gemeente-groningen`, naive UTC):
  the city's GeoServer layer has no date column and data.groningen.nl no
  metadata API;
* the largest `versionid` (an ISO timestamp per register entry) among RCE's
  Protected Sites features in the city's box on PDOK (`shared/rce.py`).  The box
  keeps a mutation elsewhere in the country from rebuilding Groningen.

A missing field raises (a register changed shape); a transport failure
degrades to the epoch through `get_json_with_retry` / `emit_freshness`.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry
from shared.rce import rijksmonumenten_modified_at

CATALOGUE_URL = "https://data.overheid.nl/data/api/3/action/package_show"
PACKAGE = "groningen-monumenten-gemeente-groningen"


def _parse(stamp: str) -> datetime:
    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def city_modified_at() -> datetime:
    payload = get_json_with_retry(CATALOGUE_URL, params={"id": PACKAGE}, timeout=60)
    stamp = (payload.get("result") or {}).get("metadata_modified")
    if not stamp:
        raise RuntimeError(f"data.overheid.nl {PACKAGE}: metadata_modified is missing")
    return _parse(stamp)


def fetch_modified_at() -> datetime:
    return max(city_modified_at(), rijksmonumenten_modified_at("NLGRQ"))


if __name__ == "__main__":
    emit_freshness("NLGRQ", fetch_modified_at, label="NLGRQ landmarks")

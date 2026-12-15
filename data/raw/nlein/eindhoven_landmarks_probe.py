#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Eindhoven's monument registers (gemeentelijke and rijksmonumenten).

The later of two stamps, each a small read:

* `metas.default.modified` of the city's `monumenten` record on
  data.eindhoven.nl (ODS writes it with a `+00:00` offset);
* the largest `versionid` (an ISO timestamp per register entry) among RCE's
  Protected Sites features in the city's box on PDOK (`shared/rce.py`).  The box
  keeps a mutation elsewhere in the country (the national register changes
  daily) from rebuilding Eindhoven.

A missing field raises (a register changed shape); a transport failure
degrades to the epoch through `get_json_with_retry` / `emit_freshness`.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry
from shared.rce import rijksmonumenten_modified_at

CITY_METADATA_URL = "https://data.eindhoven.nl/api/explore/v2.1/catalog/datasets/monumenten"


def _parse(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)


def city_modified_at() -> datetime:
    meta = get_json_with_retry(CITY_METADATA_URL)
    stamp = ((meta.get("metas") or {}).get("default") or {}).get("modified")
    if not stamp:
        raise RuntimeError("data.eindhoven.nl monumenten: metas.default.modified is missing")
    return _parse(stamp)


def fetch_modified_at() -> datetime:
    return max(city_modified_at(), rijksmonumenten_modified_at("NLEIN"))


if __name__ == "__main__":
    emit_freshness("NLEIN", fetch_modified_at, label="NLEIN landmarks")

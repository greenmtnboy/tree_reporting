#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///

"""
Fetch the last-modified timestamp for the Vancouver public trees dataset from the
OpenDataSoft catalog metadata API — a single lightweight call that avoids
downloading the full dataset just to check freshness.

API: GET https://opendata.vancouver.ca/api/explore/v2.1/catalog/datasets/public-trees
Reads: .metas.default.modified  (ISO 8601 string, e.g. "2026-03-30T13:50:58+00:00")
"""

import sys
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry

METADATA_URL = (
    "https://opendata.vancouver.ca/api/explore/v2.1/catalog/datasets/public-trees"
)


def fetch_modified_at() -> datetime:
    meta = get_json_with_retry(METADATA_URL)

    ts = meta.get("metas", {}).get("default", {}).get("modified")
    if ts is None:
        raise RuntimeError("Dataset metadata missing metas.default.modified")

    return datetime.fromisoformat(ts).astimezone(timezone.utc)


if __name__ == "__main__":
    emit_freshness("CAVAN", fetch_modified_at)

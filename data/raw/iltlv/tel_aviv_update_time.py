#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Tel Aviv's trees: a fixed date.

Every row of the layer carries the one import date, 2019-08-21, and the map
service publishes no edit stamp.  The city's weekly OSM extract rebuilds the
city, and with it re-reads the layer.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402

IMPORTED = datetime(2019, 8, 21, tzinfo=timezone.utc)


def fetch_modified_at() -> datetime:
    return IMPORTED


if __name__ == "__main__":
    emit_freshness("ILTLV", fetch_modified_at)

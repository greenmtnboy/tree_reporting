#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Rostock's tree register: the CSV's Last-Modified.

One HEAD of `geo.sv.rostock.de/download/opendata/baeume/baeume.csv`.  The
city's geodata server rewrites the file every night (its Last-Modified read
05:01 UTC on the day this was wired), whether or not a tree changed, so the
city rebuilds on each scheduled tick; the file is ~10 MB, so that costs
little.

A transport failure degrades to the epoch through `head_with_retry` /
`emit_freshness`.  A response without the header raises: the URL is not the
file it was.
"""

import sys
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, head_with_retry  # noqa: E402

SOURCE_URL = "https://geo.sv.rostock.de/download/opendata/baeume/baeume.csv"


def fetch_modified_at() -> datetime:
    header = head_with_retry(SOURCE_URL, timeout=60).headers.get("Last-Modified")
    if not header:
        raise RuntimeError(f"no Last-Modified header on {SOURCE_URL}")
    return parsedate_to_datetime(header).astimezone(timezone.utc)


if __name__ == "__main__":
    emit_freshness("DEROS", fetch_modified_at)

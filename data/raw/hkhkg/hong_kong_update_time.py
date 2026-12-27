#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Hong Kong: the newest revision date of its three layers.

The highway trees are republished each quarter and the two park datasets on
their own calendars.  The layers carry no edit stamp, so the date is read from
each dataset's metadata page (shared/csdi.py).
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.csdi import revised_at  # noqa: E402

RECORDS = (
    "hyd_rcd_1632210213867_60179",
    "lcsd_rcd_1760154188966_59086",
    "lcsd_rcd_1730101435734_98947",
)


def fetch_modified_at() -> datetime:
    return max(revised_at(record) for record in RECORDS)


if __name__ == "__main__":
    emit_freshness("HKHKG", fetch_modified_at)

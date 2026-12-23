#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Norderstedt's tree register: a fixed date.

The live view (`vek:vw_GIS_Baum`) has no date column -- no edit, survey or
felling date, on it or on its felled-trees twin -- and GeoServer's
`timeStamp` is the time of the request.  The catalogue record (GDI-DE
242f8b1a-...) is dated 2022 and does not move with the view.  So there is
nothing to read a watermark from.

This emits the day the register was wired and read, and what re-reads the
view is the city's weekly OSM extract: the staged extract's publication time
is in the published watermark, and a rebuild re-runs every partition.  An
edit in Norderstedt therefore publishes within a week, not on the day
(Belmont's arrangement).
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402

READ_ON = datetime(2026, 12, 23, tzinfo=timezone.utc)


def fetch_modified_at() -> datetime:
    return READ_ON


if __name__ == "__main__":
    emit_freshness("DENOR", fetch_modified_at)

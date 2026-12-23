#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Duisburg's street trees: a fixed date.

The MapServer layer publishes no `editingInfo` and has no edit-date column,
and the catalogue records on opendata-duisburg.de and opendata.ruhr carry
only the dataset's publication (2024-02-07), which does not move when the
WBD edits the layer.  So there is nothing to read a watermark from.

This emits the catalogue's publication date, and what re-reads the layer is
the city's weekly OSM extract: the staged extract's publication time is in
the published watermark, and a rebuild re-runs every partition.  An edit in
Duisburg therefore publishes within a week, not on the day (Belmont's
arrangement).
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402

PUBLISHED = datetime(2024, 2, 7, tzinfo=timezone.utc)


def fetch_modified_at() -> datetime:
    return PUBLISHED


if __name__ == "__main__":
    emit_freshness("DEDUI", fetch_modified_at)

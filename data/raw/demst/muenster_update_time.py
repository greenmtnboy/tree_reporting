#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Münster's tree register: a fixed date.

Münster's tree WFS (`odgruen_serv` `Baeume`, muenster_tree_info.py) has no date column
-- no edit, survey or planting-entry date -- and answers with no
Last-Modified; its GovData record moves when the portal re-harvests, not
when the data does.  So there is nothing to read a watermark from.

This emits the day the register was wired and read, and what re-reads the
layer is the city's weekly OSM extract: the staged extract's publication time
is in the published watermark, and a rebuild re-runs every partition.  An
edit in Münster therefore publishes within a week, not on the day
(Norderstedt's arrangement).
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402

READ_ON = datetime(2026, 12, 27, tzinfo=timezone.utc)


def fetch_modified_at() -> datetime:
    return READ_ON


if __name__ == "__main__":
    emit_freshness("DEMST", fetch_modified_at)

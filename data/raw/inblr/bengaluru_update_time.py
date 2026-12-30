#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Bengaluru's tree census: the staged copy's publication time.

The portal cannot be probed by a script (see bengaluru_tree_info.py), so the
city rebuilds when `tools/stage_bengaluru_census.py` publishes a new release.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))
from bengaluru_tree_info import STAGED  # noqa: E402
from shared.ingest import emit_freshness, staging_modified_at  # noqa: E402


def fetch_modified_at() -> datetime:
    return staging_modified_at(STAGED)


if __name__ == "__main__":
    emit_freshness("INBLR", fetch_modified_at)

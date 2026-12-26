#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Uijeongbu: the later 수정일 of its two dataset pages.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.data_go_kr import FileDataset, modified_at  # noqa: E402

DATASETS = (FileDataset("15095497"), FileDataset("15095501"))


def fetch_modified_at() -> datetime:
    return max(modified_at(dataset) for dataset in DATASETS)


if __name__ == "__main__":
    emit_freshness("KRUJB", fetch_modified_at)

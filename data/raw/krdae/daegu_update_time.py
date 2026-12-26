#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Daegu's street trees: the dataset page's 수정일.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.data_go_kr import FileDataset, modified_at  # noqa: E402

DATASET = FileDataset("15109655")


def fetch_modified_at() -> datetime:
    return modified_at(DATASET)


if __name__ == "__main__":
    emit_freshness("KRDAE", fetch_modified_at)

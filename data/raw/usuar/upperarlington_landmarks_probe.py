#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Upper Arlington's landmarks.

The newest `EDIT_DATE` over the NPS National Register rows inside
`CITY_BOUNDS["USUAR"]` (`shared.nrhp.national_register_modified_at`), so the
weekly landmark lane only rebuilds the parquet when the register changed.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402


def fetch_modified_at() -> datetime:
    return national_register_modified_at("USUAR", "Upper Arlington")


if __name__ == "__main__":
    emit_freshness("USUAR", fetch_modified_at, label="USUAR landmarks")

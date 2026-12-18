#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Camarillo's landmarks.

The only source is the NPS National Register, so the watermark is the newest
`EDIT_DATE` over its rows inside `CITY_BOUNDS["USCMO"]`
(`shared.nrhp.national_register_modified_at`): the weekly landmark lane only
rebuilds Camarillo's parquet when the register changed.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402


def fetch_modified_at() -> datetime:
    return national_register_modified_at("USCMO", "Camarillo")


if __name__ == "__main__":
    emit_freshness("USCMO", fetch_modified_at, label="USCMO landmarks")

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Ventura's landmarks.

The latest of two stamps, so the weekly landmark lane only rebuilds
Ventura's parquet when a register has changed:

* the City's `Historic Resources` layer (`WMAS/searchpublicWMAS/MapServer/14`
  on map.cityofventura.net) is a MapServer layer with no `editingInfo`, no
  date column and no portal item, so its watermark is a constant bumped by
  hand: the day the layer was last reviewed (Launceston's and Vienna's
  contract).  Bump `LAST_REVIEWED` after checking the register;
* the NPS National Register rows inside `CITY_BOUNDS["USVEN"]`
  (`shared.nrhp.national_register_modified_at`).
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402

LAST_REVIEWED = datetime(2026, 11, 30, tzinfo=timezone.utc)


def fetch_modified_at() -> datetime:
    return max(LAST_REVIEWED, national_register_modified_at("USVEN", "Ventura"))


if __name__ == "__main__":
    emit_freshness("USVEN", fetch_modified_at, label="USVEN landmarks")

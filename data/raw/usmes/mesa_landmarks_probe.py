#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Mesa's landmarks.

The latest of two stamps, so the weekly landmark lane only rebuilds Mesa's
parquet when a register has changed:

* the City's `Historic Landmark` layer (`Planning/PlanningLayers/MapServer/10`
  on gis.mesaaz.gov) is a MapServer layer with no `editingInfo` and no edit
  date column, so its watermark is a constant bumped by hand: the day the
  layer was last reviewed (Ventura's contract).  Bump `LAST_REVIEWED` after
  checking the register (its newest designation is 2023, the Nile Theater);
* the NPS National Register rows inside `CITY_BOUNDS["USMES"]`
  (`shared.nrhp.national_register_modified_at`).
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402

LAST_REVIEWED = datetime(2026, 12, 18, tzinfo=timezone.utc)


def fetch_modified_at() -> datetime:
    return max(LAST_REVIEWED, national_register_modified_at("USMES", "Mesa"))


if __name__ == "__main__":
    emit_freshness("USMES", fetch_modified_at, label="USMES landmarks")

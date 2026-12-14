#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Nijmegen's tree register.

`MAX(DD_BIJGEWERKT)` ("date updated") on the WFS layer, read as one feature
sorted descending.  It is an export stamp, not an edit stamp: every row
carries the same date (2026-12-08 on all 70,734 rows read 2026-12-09), so it
moves each time the city re-exports its management system (BOR) to the
service, which looks nightly.  Nijmegen therefore rebuilds on each tick of
its twice-weekly cron; at 70k rows (one ~70 MB read, about ten seconds) that
is the cheap side of the trade, and there is nothing finer to read:

* the register has no per-row edit date;
* the GeoServer sends no Last-Modified or ETag, and its capabilities'
  `updateSequence` counts configuration changes, not data;
* the data.overheid.nl record (`odn-bomen`) was last modified 2025-09-02 and
  its `modified` says 2024-10-28, while the register holds 3,708 trees
  planted in 2025 -- the catalogue does not follow the data, and
  opendata.nijmegen.nl exposes no CKAN API.

`wfs_max_property` raises when the column is missing or empty (the register
changing shape) and lets a transport failure degrade to the epoch through
`emit_freshness`, so Nijmegen sits out that run.  Helsinki's probe is the
same trade.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.wfs import WfsLayer, wfs_max_property

# Kept in step with `nijmegen_tree_info.py`.
LAYER = WfsLayer(
    "https://services.nijmegen.nl/geoservices/extern_BOR_Groen/ows",
    "extern_BOR_Groen:GRN_BOMEN",
    timeout=120,
)


def fetch_modified_at() -> datetime:
    return wfs_max_property(LAYER, "DD_BIJGEWERKT")


if __name__ == "__main__":
    emit_freshness("NLNIJ", fetch_modified_at)

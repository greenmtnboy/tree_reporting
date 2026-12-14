#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Haarlem's tree register.

The GeoServer WFS sends no Last-Modified or ETag, and the layer carries no
per-row edit date.  The only change signal it publishes is `etl_run`, the
date of the nightly ETL that rebuilds `bor_bomen` from the city's asset
system (one value on every row: 2026-12-09 when the city was wired).
`wfs_max_property` reads it with one feature sorted descending.

`etl_run` moves every night whether or not a tree changed, so the city
rebuilds at each scheduled tick rather than only when the register moves.
That is accepted: nothing cheaper says whether the rows changed, and the
register is small (75k rows, one 47 MB read).  An outage degrades through
`get_json_with_retry`; a layer without the column raises, because that is
the service's schema moving.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.wfs import WfsLayer, wfs_max_property
from shared.ingest import emit_freshness

LAYER = WfsLayer("https://data.haarlem.nl/geoserver/wfs", "gemeentehaarlem:bor_bomen", timeout=60)


def fetch_modified_at() -> datetime:
    return wfs_max_property(LAYER, "etl_run")


if __name__ == "__main__":
    emit_freshness("NLHAA", fetch_modified_at)

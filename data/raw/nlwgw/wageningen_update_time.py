#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Wageningen's tree layer.

The server stamps neither the layer nor its rows, so nothing says when the
register last moved. The watermark is the Monday of the current week, read
only after the layer has answered with the columns the ingest reads
(`shared.dutch.start_of_week`): it bounds how old the published trees can be
at one read of the layer a week.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import start_of_week
from shared.ingest import emit_freshness
from shared.platforms.arcgis import FeatureLayer

# Kept in step with `wageningen_tree_info.py`.
LAYER = FeatureLayer(
    "https://geoportaal.wageningen.nl/arcgis/rest/services/"
    "Thema/Bomen/FeatureServer/0",
    timeout=60,
)
REQUIRED_FIELDS = frozenset({"link", "SOORT_WET", "Jaar", "Stamdiameter", "BOOMHOOGTE"})

if __name__ == "__main__":
    emit_freshness("NLWGW", lambda: start_of_week(LAYER, REQUIRED_FIELDS))

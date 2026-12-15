#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Luxembourg City's tree register.

The Service Parcs layer stamps neither itself (no `editingInfo`) nor its rows,
so the watermark is Monday 00:00 UTC once the layer has answered with the
columns the ingest reads (`shared.dutch.start_of_week`, Fareham's rule): the
city's trees rebuild at most weekly, and a layer that lost a column fails.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.dutch import start_of_week  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.arcgis import FeatureLayer  # noqa: E402

# Kept in step with `luxembourg_tree_info.py`.
LAYER = FeatureLayer(
    "https://maps.vdl.lu/arcgis/rest/services/DYNDATA/SCENERY/FeatureServer/0",
    timeout=60,
)
REQUIRED = frozenset({"BAUMID", "BAUMART", "SORTE", "KRONENDURCHMESSER", "PFLANZDATUM"})

if __name__ == "__main__":
    emit_freshness("LULUX", lambda: start_of_week(LAYER, REQUIRED))

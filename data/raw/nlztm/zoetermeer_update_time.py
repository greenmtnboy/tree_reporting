#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Zoetermeer's tree inventory.

The `Public/Bomen` MapServer layer publishes no `editingInfo` and no edit or
mutation date per row (`BMN_INSPECTIEDATUM` is empty on every row).  What it
has is `BMN_LAAD_DATUM`, the time the layer was last loaded, the same on every
row (2026-12-09 01:47 UTC when the city was wired; the service says it is
refreshed weekly).  `field_max` reads MAX of it with one statistics query, so
the city rebuilds after each reload -- at worst once per reload whether or not
a tree changed, which for 47k rows is cheap.  A layer that drops the column
raises, because that is a schema change.

The server omits its TLS intermediate; `shared/tls_intermediates.py` (see the ingest)
supplies it with verification still on.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, field_max  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://geoportaal.zoetermeer.nl/arcgis/rest/services/Public/Bomen/MapServer/0",
    timeout=60,
)


def fetch_modified_at() -> datetime:
    return field_max(LAYER, "BMN_LAAD_DATUM")


if __name__ == "__main__":
    emit_freshness("NLZTM", fetch_modified_at)

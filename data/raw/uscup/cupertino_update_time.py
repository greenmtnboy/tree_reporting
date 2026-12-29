#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Cupertino's tree inventory: the newest `last_edited_date`.

The map service publishes no `editingInfo`, but every row carries its editor
stamp, and removals are edits here (`Status` changes; rows stay).
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, field_max  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://gis.cupertino.org/cupgis/rest/services/Public/Trees/MapServer/29", timeout=60
)


def fetch_modified_at() -> datetime:
    return field_max(LAYER, "last_edited_date")


if __name__ == "__main__":
    emit_freshness("USCUP", fetch_modified_at)

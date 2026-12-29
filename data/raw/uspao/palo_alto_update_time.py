#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Palo Alto's tree inventory.

The layer's `editingInfo.dataLastEditDate`, which moves when the City uploads
the layer again (2026-08-10 when it was wired).  The field list is checked
against the columns the ingest reads, and a layer answering no rows raises:
that is the portal changing shape, and it must not freeze the city silently.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import (  # noqa: E402
    FeatureLayer,
    feature_count,
    layer_last_edit,
    layer_metadata,
)
from shared.ingest import emit_freshness  # noqa: E402

LAYER = FeatureLayer(
    "https://services6.arcgis.com/evmyRZRrsopdeog7/arcgis/rest/services/TreeData/FeatureServer/0",
    timeout=60,
)

# The columns palo_alto_tree_info.py reads.
REQUIRED_FIELDS = frozenset({
    "OBJECTID", "GID", "PRIVATE", "SPECIES", "DIAMETERBREASTHEIGHT", "CANOPYWIDTH", "TRUNKCOUNT",
})


def fetch_modified_at() -> datetime:
    fields = {f.get("name") for f in layer_metadata(LAYER).get("fields") or []}
    missing = REQUIRED_FIELDS - fields
    if missing:
        raise RuntimeError(f"{LAYER.base} lacks {sorted(missing)} (has {sorted(fields)})")
    if feature_count(LAYER) <= 0:
        raise RuntimeError(f"{LAYER.base} answers no rows")
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("USPAO", fetch_modified_at)

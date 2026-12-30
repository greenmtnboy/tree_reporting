#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Pinellas County's tree inventory.

The hosted layer `Pinellas_County_Tree_Inventory/FeatureServer/23` publishes
`editingInfo`; its `dataLastEditDate` moves only when rows change
(2022-12-13 in November 2026, the layer's one load), not on a schema-only
edit.  `layer_last_edit` reads it and raises if the block disappears (a
schema question); an outage degrades through `emit_freshness`.

The date is read from the staged copy (`shared/county_layers.py`): the
`register-pinellas` job stamps every row with it, so this probe never
asks the server.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.county_layers import PINELLAS  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402


def fetch_modified_at() -> datetime:
    return PINELLAS.modified_at()


if __name__ == "__main__":
    emit_freshness("USPIE", fetch_modified_at)

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Baton Rouge's tree inventory.

The hosted layer `Tree_Inventory_Map1/FeatureServer/7` publishes
`editingInfo`; its `dataLastEditDate` moves only when rows change (2023-09-14
in November 2026), not on a schema-only edit.  `layer_last_edit` reads it and
raises if the block disappears (a schema question); an outage degrades
through `emit_freshness`.

The date is read from the staged copy (`shared/county_layers.py`): the
`register-batonrouge` job stamps every row with it, so this probe never
asks the server.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.county_layers import BATON_ROUGE  # noqa: E402
from shared.ingest import emit_freshness


def fetch_modified_at() -> datetime:
    return BATON_ROUGE.modified_at()


if __name__ == "__main__":
    emit_freshness("USBTR", fetch_modified_at)

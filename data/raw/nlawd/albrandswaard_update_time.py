#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Albrandswaard's trees in the BAR register.

The shared hosted layer's `editingInfo.dataLastEditDate` (2024-05-29 when the
city was wired): the three BAR towns are reloaded together.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.bar_trees import LAYER
from shared.ingest import emit_freshness
from shared.platforms.arcgis import layer_last_edit

if __name__ == "__main__":
    emit_freshness("NLAWD", lambda: layer_last_edit(LAYER))

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Oudewater's trees in the register Woerden keeps.

The hosted layer's `editingInfo.dataLastEditDate` (2026-02-02 when the city
was wired): the two councils are reloaded together.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.platforms.arcgis import layer_last_edit
from shared.woerden_trees import LAYER

if __name__ == "__main__":
    emit_freshness("NLODW", lambda: layer_last_edit(LAYER))

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Antwerp's landmarks (the Flemish heritage designations).

The Mercator layers publish no layer stamp and no edit-date column, so this
reads the latest designation in force for Antwerp: `MAX(geld_start)` over the
three layers `antwerp_landmarks.py` reads, filtered the same way, one row per
layer.  It moves when a new protection takes effect in Antwerp; a repeal (the
row leaves the layer) or a renamed object waits for the next new designation,
which for a register amended a few times a year in one city is acceptable.

A layer with no dated Antwerp row raises -- the register changing shape -- and
a transport failure degrades to the epoch through `emit_freshness`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness
from shared.onroerend_erfgoed import register_modified_at


if __name__ == "__main__":
    emit_freshness("BEANR", lambda: register_modified_at("Antwerpen"), label="BEANR landmarks")

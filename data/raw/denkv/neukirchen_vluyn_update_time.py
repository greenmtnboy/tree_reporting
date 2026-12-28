#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Neukirchen-Vluyn's trees: the staged Kreis Wesel road trees' stamp.

The layer has no date column, so the staged copy carries the Monday of the
week the `register-kreiswesel` job read it (`shared/kreis_wesel_trees.py`).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.kreis_wesel_trees import modified_at  # noqa: E402


if __name__ == "__main__":
    emit_freshness("DENKV", modified_at)

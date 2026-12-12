#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy"]
# ///
"""Wijk bij Duurstede's landmarks: its named rijksmonumenten (RCE via PDOK, CC BY 4.0),
inside municipality GM0352.  See shared/rce.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit
from shared.rce import rijksmonumenten_table

if __name__ == "__main__":
    emit(rijksmonumenten_table("NLWBD", "GM0352", "wijk_bij_duurstede"))

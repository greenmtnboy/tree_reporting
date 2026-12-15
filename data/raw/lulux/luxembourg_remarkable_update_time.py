#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Luxembourg City's remarkable trees (NOTABLE_LULUX).

The newer of the city's list, which stamps nothing (Monday 00:00 UTC once it
answers, as `luxembourg_update_time.py`), and the national register's
`last_update` on data.public.lu (`shared.anf.modified_at`).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.anf import modified_at  # noqa: E402
from shared.dutch import start_of_week  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.arcgis import FeatureLayer  # noqa: E402

# Kept in step with `luxembourg_remarkable_trees.py`.
LAYER = FeatureLayer(
    "https://maps.vdl.lu/arcgis/rest/services/DYNDATA/CULTURE_LOISIRS/FeatureServer/19",
    timeout=60,
)
REQUIRED = frozenset({"STRINGGUID", "BAUMART"})

if __name__ == "__main__":
    emit_freshness("LULUX", lambda: max(start_of_week(LAYER, REQUIRED), modified_at(60)))

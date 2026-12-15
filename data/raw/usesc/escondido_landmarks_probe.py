#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Escondido's landmarks.

The latest of two stamps, so the weekly landmark lane only rebuilds
Escondido's parquet when a register has changed:

* the City's `HistoricSurveys/FeatureServer/0` layer (the survey that flags
  the Local Register): an ArcGIS Online hosted layer with `editingInfo`
  (`dataLastEditDate` 2025-04-01 on 2026-11-30);
* the NPS National Register rows inside `CITY_BOUNDS["USESC"]`
  (`shared.nrhp.national_register_modified_at`).
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402
from shared.ingest import emit_freshness  # noqa: E402
from shared.nrhp import national_register_modified_at  # noqa: E402

SURVEY = FeatureLayer(
    "https://services2.arcgis.com/eJcVbjTyyZIzZ5Ye/arcgis/rest/services/"
    "HistoricSurveys/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return max(layer_last_edit(SURVEY), national_register_modified_at("USESC", "Escondido"))


if __name__ == "__main__":
    emit_freshness("USESC", fetch_modified_at, label="USESC landmarks")

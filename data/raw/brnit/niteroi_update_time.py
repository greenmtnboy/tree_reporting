#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Niterói's tree register: the layer's last edit, which moves daily.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.arcgis import FeatureLayer, layer_last_edit  # noqa: E402

LAYER = FeatureLayer(
    "https://sig.niteroi.rj.gov.br/server/rest/services/Hosted/"
    "NGP_SECONSER_ARBORIBUS_P_ARBORIBUS_PUBLICO/FeatureServer/0"
)


def fetch_modified_at() -> datetime:
    return layer_last_edit(LAYER)


if __name__ == "__main__":
    emit_freshness("BRNIT", fetch_modified_at)

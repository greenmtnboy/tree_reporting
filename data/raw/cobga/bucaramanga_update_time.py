#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Freshness probe for Bucaramanga's trees: when the dataset's rows last changed on datos.gov.co.
"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness  # noqa: E402
from shared.platforms.socrata import SocrataDataset, rows_updated_at  # noqa: E402

DATASET = SocrataDataset("www.datos.gov.co", "puap-u3gu")


def fetch_modified_at() -> datetime:
    return rows_updated_at(DATASET)


if __name__ == "__main__":
    emit_freshness("COBGA", fetch_modified_at)

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Dortmund's tree register.

Reads `metas.default.data_processed` from the OpenDataSoft catalogue record
of `baumkataster` on open-data.dortmund.de -- one small JSON request.  The
city re-uploads the register every night and the portal stamps each upload
(`data_processed`, equal to `modified`), so the watermark moves daily and the
city rebuilds on each scheduled tick; the export is ~10 MB, so that costs
little, and the dataset has no finer signal (`edatum` and `fortfuhru`, the
creation and update dates, are empty on all but 22 rows).

A transport failure or a maintenance page degrades to the epoch through
`get_json_with_retry` / `emit_freshness`, so Dortmund sits out that run.  A
record without the field raises: the portal changed shape, and degrading
would freeze the city silently.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry

METADATA_URL = "https://open-data.dortmund.de/api/explore/v2.1/catalog/datasets/baumkataster"


def fetch_modified_at() -> datetime:
    meta = get_json_with_retry(METADATA_URL)
    default = (meta.get("metas") or {}).get("default") or {}
    stamp = default.get("data_processed") or default.get("modified")
    if not stamp:
        raise RuntimeError(
            "open-data.dortmund.de baumkataster: metas.default.data_processed is missing"
        )
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)


if __name__ == "__main__":
    emit_freshness("DEDTM", fetch_modified_at)

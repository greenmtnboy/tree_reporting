#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Würzburg's tree register.

Reads `metas.default.data_processed` from the OpenDataSoft catalogue record
of `baumkataster_stadt_wuerzburg` on wuerzburg.opendatasoft.com -- one small
JSON request.  The portal stamps it when the data is re-uploaded (it read
2026-06-30 when this was wired, while `metadata_processed` had moved in
November: a metadata edit does not move it), so the city rebuilds when the
Gartenamt uploads a new register and otherwise sits out.

A transport failure or a maintenance page degrades to the epoch through
`get_json_with_retry` / `emit_freshness`.  A record without the field raises:
the portal changed shape, and degrading would freeze the city silently.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry

METADATA_URL = (
    "https://wuerzburg.opendatasoft.com/api/explore/v2.1/catalog/datasets/baumkataster_stadt_wuerzburg"
)


def fetch_modified_at() -> datetime:
    meta = get_json_with_retry(METADATA_URL)
    default = (meta.get("metas") or {}).get("default") or {}
    stamp = default.get("data_processed") or default.get("modified")
    if not stamp:
        raise RuntimeError(
            "wuerzburg.opendatasoft.com baumkataster_stadt_wuerzburg: "
            "metas.default.data_processed is missing"
        )
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(timezone.utc)


if __name__ == "__main__":
    emit_freshness("DEWUE", fetch_modified_at)

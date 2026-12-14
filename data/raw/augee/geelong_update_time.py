#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for the City of Greater Geelong's tree inventory.

One call to the OpenDataSoft catalogue record of `plaprodplacestreepoints_prod`
on the Geelong Data Exchange, reading `.metas.default.data_processed`, the
time the portal last re-ingested the records.  Not `modified`, Ballarat's and
Melbourne's field: this dataset sets `modified_updates_on_data_change: false`,
and its `modified` has read 2019-03-07 ever since, while the records carry
2026 plantings.  `data_processed` read 2026-12-06T16:11:46Z on 2026-12-09.

An outage (holding page, 5xx, reset connection) degrades through
`get_json_with_retry`; a payload without the field raises, because that is
the portal's schema moving, not the portal being down.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry

METADATA_URL = (
    "https://www.geelongdataexchange.com.au/api/explore/v2.1/catalog/datasets/"
    "plaprodplacestreepoints_prod"
)


def fetch_modified_at() -> datetime:
    meta = get_json_with_retry(METADATA_URL, timeout=60)
    ts = ((meta.get("metas") or {}).get("default") or {}).get("data_processed")
    if not ts:
        raise RuntimeError("Geelong trees metadata missing metas.default.data_processed")
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


if __name__ == "__main__":
    emit_freshness("AUGEE", fetch_modified_at)

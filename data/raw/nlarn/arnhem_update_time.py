#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "pytrilogy>=0.3.580", "requests"]
# ///
"""Freshness probe for Arnhem's tree register.

The `OpenData/Bomenkaart` MapServer layer publishes no `editingInfo` and no
edit-date column, so the watermark is the newest `INSPECTIEDATUM` ("inspection
date"), asked as one `outStatistics` MAX row.  The city's tree inspections are
continuous (dates 2022-05 .. 2026-12-08 on 2026-12-09, with a new date most
working days) and the layer carries each one the day after, so the stamp
moves when the register does; Arnhem then rebuilds on most ticks of its
twice-weekly cron, which at 47k rows in 24 small pages is cheap.

`INSPECTIEDATUM` is a *string* column (`YYYY-MM-DD`, empty on 4,580 rows), so
`shared.platforms.arcgis.field_max`, which reads Esri epoch milliseconds,
cannot read it; the statistics query is built here instead.  The ISO
spelling sorts as text, and the query is bounded by today, so one row keyed
in the future cannot pin the watermark there and freeze the city.

An outage degrades through `get_json_with_retry`; an empty or unparseable
maximum raises, because that is the layer changing shape.
"""

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import emit_freshness, get_json_with_retry
from shared.platforms.arcgis import FeatureLayer

# Kept in step with `arnhem_tree_info.py`.
LAYER = FeatureLayer(
    "https://geo.arnhem.nl/arcgis/rest/services/OpenData/Bomenkaart/MapServer/0",
    timeout=60,
)
COLUMN = "INSPECTIEDATUM"


def fetch_modified_at() -> datetime:
    today = datetime.now(timezone.utc).date().isoformat()
    payload = get_json_with_retry(
        LAYER.query_url,
        params={
            "where": f"{COLUMN} <= '{today}' AND {COLUMN} <> ''",
            "outStatistics": json.dumps([{
                "statisticType": "max",
                "onStatisticField": COLUMN,
                "outStatisticFieldName": "max_value",
            }]),
            "f": "json",
        },
        timeout=LAYER.timeout,
    )
    features = payload.get("features") or []
    attrs = (features[0].get("attributes") or {}) if features else {}
    raw = next((v for k, v in attrs.items() if k.lower() == "max_value"), None)
    if not raw:
        raise RuntimeError(f"Arnhem: MAX({COLUMN}) came back empty on {LAYER.base}")
    try:
        newest = date.fromisoformat(str(raw).strip()[:10])
    except ValueError as e:
        raise RuntimeError(f"Arnhem: cannot read MAX({COLUMN})={raw!r} as a date") from e
    return datetime(newest.year, newest.month, newest.day, tzinfo=timezone.utc)


if __name__ == "__main__":
    emit_freshness("NLARN", fetch_modified_at)

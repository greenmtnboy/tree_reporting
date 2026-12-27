#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""San Francisco's designated landmarks.

Source: "Landmarks" (`rzic-39gi`) on data.sf.gov, the Planning Department's
register: 402 site polygons (2026-12-27), of which 399 are named and
published.  The rest are proposals with nothing but an outline.

Rows come from `/resource/{id}`, through `shared.platforms.socrata`.  Until
December 2026 this read `/api/views/{id}/rows.csv`, Socrata's SODA1 export,
which the platform retired on 2026-12-16 and now answers with 410 Gone.  The
410 is about that address, not the dataset.

The host is data.sf.gov: the old data.sfgov.org refuses the row query (see
`sf_tree_info.py`).
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.socrata import SocrataDataset, iter_rows
from shared.platforms.wfs import geojson_to_wkt

DATASET = SocrataDataset("data.sf.gov", "rzic-39gi")

SELECT = "objectid,name,landmarkno,address,proptype,yearbuilt,yeardes,desage,the_geom"


def whole(value) -> int | None:
    """Socrata serves a number column as text; null is a missing key."""
    return None if value is None else int(float(value))


def transform(rows: list[dict]) -> pa.Table:
    named = [r for r in rows if r.get("objectid") and (r.get("name") or "").strip()]
    if len(named) < len(rows):
        print(
            f"San Francisco landmarks ingest: dropped {len(rows) - len(named)} rows with no id or a blank name",
            file=sys.stderr,
        )

    def column(key: str, convert=lambda v: v) -> list:
        return [convert(r.get(key)) for r in named]

    return pa.table(
        {
            # The city prefix makes landmark_id globally unique.
            "OBJECTID": pa.array([f"sf-{whole(r['objectid'])}" for r in named], type=pa.string()),
            "name": pa.array(column("name"), type=pa.string()),
            "city": pa.array(["USSFO"] * len(named), type=pa.string()),
            "landmarkno": pa.array(column("landmarkno", whole), type=pa.int64()),
            "address": pa.array(column("address"), type=pa.string()),
            "proptype": pa.array(column("proptype"), type=pa.string()),
            "yearbuilt": pa.array(column("yearbuilt", whole), type=pa.int64()),
            "yeardes": pa.array(column("yeardes", whole), type=pa.int64()),
            "desage": pa.array(column("desage", whole), type=pa.int64()),
            "the_geom": pa.array(column("the_geom", geojson_to_wkt), type=pa.string()),
        }
    )


def landmarks() -> pa.Table:
    rows: list[dict] = []
    for page in iter_rows(DATASET, select=SELECT):
        rows.extend(page)
    return transform(rows)


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

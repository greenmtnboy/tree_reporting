#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""New York City's designated individual landmarks.

Source: "Individual Landmark Sites" (`buis-pvji`) on data.cityofnewyork.us,
the Landmarks Preservation Commission's own register: 1,545 site polygons with
name, LP number and borough (2026-12-27).

Rows come from `/resource/{id}`, through `shared.platforms.socrata`.  Until
December 2026 this read `/api/views/{id}/rows.csv`, Socrata's SODA1 export,
which the platform retired on 2026-12-16 and now answers with 410 Gone.  The
410 is about that address, not the dataset.

**The LP number is not unique.**  It is the designation, and one designation
can cover several sites: LP-01961 is 66 rows, five others are two each (1,475
distinct over 1,545 rows).  Every site is published, under its designation's
number, as it always has been.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.socrata import SocrataDataset, iter_rows
from shared.platforms.wfs import geojson_to_wkt

DATASET = SocrataDataset("data.cityofnewyork.us", "buis-pvji")

SELECT = "lpc_lpnumb,lpc_name,borough,the_geom"


def transform(rows: list[dict]) -> pa.Table:
    landmark_id: list[str] = []
    name: list[str] = []
    borough: list[str | None] = []
    the_geom: list[str | None] = []
    skipped = 0

    for rec in rows:
        number = rec.get("lpc_lpnumb")
        label = rec.get("lpc_name")
        if not number or not label:
            skipped += 1
            continue
        landmark_id.append(f"nyc-{number}")
        name.append(label)
        # Socrata leaves a null column out of the record.
        borough.append(rec.get("borough"))
        the_geom.append(geojson_to_wkt(rec.get("the_geom")))

    if skipped:
        print(f"New York landmarks: skipped {skipped} row(s) without an LP number or name", file=sys.stderr)

    return pa.table(
        {
            "landmark_id": pa.array(landmark_id, type=pa.string()),
            "name": pa.array(name, type=pa.string()),
            "city": pa.array(["USNYC"] * len(landmark_id), type=pa.string()),
            "borough": pa.array(borough, type=pa.string()),
            "the_geom": pa.array(the_geom, type=pa.string()),
        }
    )


def landmarks() -> pa.Table:
    rows: list[dict] = []
    for page in iter_rows(DATASET, select=SELECT):
        rows.extend(page)
    return transform(rows)


if __name__ == "__main__":
    raise SystemExit(run(landmarks))

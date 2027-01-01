#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Bengaluru's BBMP tree census, from a staged copy of OpenCity's release.

Source: https://data.opencity.in/dataset/bengaluru-tree-census-data (BBMP, via
OpenCity; "Other (Public Domain)").  The July 2026 release is a zip holding one
GeoJSON of points.

**Never read from the portal.**  data.opencity.in answers scripts with a
browser challenge, so a person downloads the release and
`tools/stage_bengaluru_census.py` publishes it as
`staging/inblr_census_staging.parquet`; this file and the freshness probe read
only that object.

Field mapping:
  KGISTreeID -> tree_id (prefixed "inblr-")
  TreeName   -> species (a binomial with its authorship; "Others" is Unknown)
  geometry   -> longitude, latitude (WGS84)

The census publishes no size and no planting date.  Rows whose id contains
"loadtesting" are the survey app's test data and are dropped.  Some ids are
repeated: such a row, or one with no id, is keyed by its position instead, and
rows that then share a point are dropped unless they are one tree recorded
twice (`drop_stacked_coordinates`).  Measured on July 2026: 702,109 rows, 1,093
of test data, 2,827 keyed by position, 3,288 outside the boundary, 697,650 kept.

**The census does not cover the city.**  144 of the 198 wards have trees in it;
54 have none (28-34, 36-42 and 98-103 among them) and ten more hold under 50,
against a median of 2,350.  Only OpenStreetMap's trees stand there.

**About 84,000 trees (12%) share a point with others**, up to 131 at one.  They
are kept: the ids there are one locator code and a running number (`...DLD001` to
`...DLD131`) over mixed species, so the surveyor logged a group of trees from one
GPS fix.  Each is a real tree whose own position the census does not hold.
"""

import io
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    get_with_retry,
    normalize_species,
    staging_url,
    validate_coordinates,
)

STAGED = "inblr_census_staging.parquet"
TEST_DATA = "loadtesting"
# The census's label for a tree nobody identified: about a quarter of it.
UNIDENTIFIED = "Others"


def species_of(name: str | None) -> str | None:
    species = normalize_species(name)
    return "Unknown" if species == UNIDENTIFIED else species


def build_table(census: pa.Table) -> pa.Table:
    """The census rows, `kgis_tree_id, tree_name, longitude, latitude`, in the tree schema."""
    rows = [
        (" ".join((kgis_id or "").split()), name, lon, lat)
        for kgis_id, name, lon, lat in zip(
            *(census[c].to_pylist() for c in ("kgis_tree_id", "tree_name", "longitude", "latitude"))
        )
    ]
    real = [r for r in rows if TEST_DATA not in r[0].lower()]
    placed = [r for r in real if r[2] is not None and r[3] is not None]
    uses = Counter(r[0] for r in placed)
    by_position = sum(not r[0] or uses[r[0]] > 1 for r in placed)
    print(
        f"Bengaluru census: {len(rows)} row(s); dropped {len(rows) - len(real)} of test data and "
        f"{len(real) - len(placed)} with no position; {by_position} keyed by position "
        f"(id missing or repeated)",
        file=sys.stderr,
    )
    n = len(placed)
    table = pa.table({
        "tree_id": pa.array(
            [
                f"inblr-{kgis_id}" if kgis_id and uses[kgis_id] == 1 else coordinate_tree_id("inblr", lon, lat)
                for kgis_id, _, lon, lat in placed
            ],
            type=pa.string(),
        ),
        "city": pa.array(["INBLR"] * n, type=pa.string()),
        "species": pa.array([species_of(name) for _, name, _, _ in placed], type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array([lat for *_, lat in placed], type=pa.float64()),
        "longitude": pa.array([lon for _, _, lon, _ in placed], type=pa.float64()),
        "diameter_at_breast_height": pa.array([None] * n, type=pa.float64()),
    })
    return drop_stacked_coordinates(table, label="Bengaluru census", identical=("species",))


def tree_info() -> pa.Table:
    body = get_with_retry(staging_url(STAGED), timeout=300).content
    table = build_table(pq.read_table(io.BytesIO(body)))
    table = validate_coordinates(table, city="Bengaluru", city_code="INBLR")
    return enforce_tree_schema(table, city="Bengaluru", data_source="BENGALURU_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

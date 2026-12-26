#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Tel Aviv-Yafo's trees: layer 628 (`עצים`) of the city's GIS.

The municipality's 2016 and 2017 tree surveys, imported once in August 2019:
39,312 rows, used with attribution to the municipality.

**Only part of it can be placed.**  8,002 rows have no position, and the
survey put whole groves on one point (up to 38 trees), so 25,324 points hold
the other 31,310.  No column is a tree number: `oid` and `UniqueId` count the
rows.  A tree is therefore keyed on its position, and the trees that share a
point with another kind are dropped, some 8,400; where they agree on the
species one is kept.

`tree_name` is the Hebrew name (`shared.species.hebrew`); `scientific_name`
is filled on 2,432 rows, too few and too misspelt to prefer.  There is no
size or planting date.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.species.hebrew import species_from_hebrew_name  # noqa: E402
from shared.tree_rows import tree_table  # noqa: E402

LAYER = FeatureLayer(
    "https://gisn.tel-aviv.gov.il/arcgis/rest/services/IView2/MapServer/628",
    timeout=300,
)
OUT_FIELDS = "oid,tree_name"

ID_PREFIX = "telaviv"


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        lat, lon = esri_point(feature.get("geometry"))
        if lat is None:
            continue
        rows.append(
            {
                "tree_id": coordinate_tree_id(ID_PREFIX, lon, lat),
                "species": species_from_hebrew_name(feature["attributes"].get("tree_name")),
                "latitude": lat,
                "longitude": lon,
            }
        )
    return tree_table("ILTLV", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="oid")
    table = stream_to_table(pages, transform, label="Tel Aviv")
    table = drop_stacked_coordinates(table, label="Tel Aviv", identical=("species",))
    table = validate_coordinates(table, city="Tel Aviv", city_code="ILTLV")
    return enforce_tree_schema(table, city="Tel Aviv", data_source="TEL_AVIV_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

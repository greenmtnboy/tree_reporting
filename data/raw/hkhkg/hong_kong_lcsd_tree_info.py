#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Hong Kong's park trees: the Leisure and Cultural Services Department, on CSDI.

Two datasets of one shape: the trees of the department's venues other than
the major parks (`lcsd_rcd_1760154188966_59086`, 99,420) and those of the
major parks (`lcsd_rcd_1730101435734_98947`, 29,874), on the terms of the
highway trees (`hong_kong_tree_info.py`).  The two share no tree.

**No tree number is published**, so a tree is keyed on its position.  The
layers' own geometry is rounded to five decimals of a degree, a metre, which
puts neighbours on one point; the `X` and `Y` columns hold the Hong Kong 1980
Grid position to a tenth of a millimetre and are read instead
(`shared.transverse_mercator`).  Trees that still share a position cannot be
told apart and are dropped, one kept where the species agrees.

`Scientific_Name` is the binomial.  No size, height or planting date.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.csdi import latin_name, tree_layer  # noqa: E402
from shared.ingest import (  # noqa: E402
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import iter_features  # noqa: E402
from shared.transverse_mercator import HK1980_GRID  # noqa: E402
from shared.tree_rows import tree_table  # noqa: E402

LAYERS = (
    tree_layer("lcsd_rcd_1760154188966_59086"),  # venues other than major parks
    tree_layer("lcsd_rcd_1730101435734_98947"),  # major parks
)
ID_PREFIX = "lcsd"


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        lat, lon = HK1980_GRID.to_wgs84(float(attrs["X"]), float(attrs["Y"]))
        rows.append(
            {
                "tree_id": coordinate_tree_id(ID_PREFIX, lon, lat),
                "species": latin_name(attrs.get("Scientific_Name")),
                "latitude": lat,
                "longitude": lon,
            }
        )
    return tree_table("HKHKG", rows)


def tree_info() -> pa.Table:
    table = pa.concat_tables(
        stream_to_table(
            iter_features(layer, out_fields="OBJECTID,Scientific_Name,X,Y"), transform, label="Hong Kong LCSD"
        )
        for layer in LAYERS
    )
    table = drop_stacked_coordinates(table, label="Hong Kong LCSD", identical=("species",))
    table = validate_coordinates(table, city="Hong Kong", city_code="HKHKG")
    return enforce_tree_schema(table, city="Hong Kong", data_source="HONGKONG_LCSD")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

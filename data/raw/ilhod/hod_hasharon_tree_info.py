#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Hod HaSharon's 2023 tree survey, on ArcGIS Online.

20,367 trees on public ground and in its schools and public institutions
(`PUBLICC` tells them apart; both are kept). The layer states no licence, so the trees are displayed with attribution only.

**Keyed on `NUM`**, the survey number, where it names one tree; the few it
repeats, usually on different trees, fall back to the position.

`SPECIES` is the Hebrew name (`shared.species.hebrew`).  **`TRUNK_DIMM` is the
trunk diameter in centimetres, with the stems of a multi-stem tree written
out**, `10+10` or `3+2+2` (2,793 rows): published as the combined diameter
(docs/MULTI_STEM.md) with the stem count.  `HEIGHT` and `CANOPY_DIM` are in
metres.
"""

import sys
from pathlib import Path
from urllib.parse import quote

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.diameters import combined_diameter, stem_count  # noqa: E402
from shared.ingest import (  # noqa: E402
    cm_to_inches,
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.species.hebrew import species_from_hebrew_name  # noqa: E402
from shared.tree_rows import number_or_position_ids, positive, tree_table  # noqa: E402

LAYER = FeatureLayer(
    "https://services9.arcgis.com/Gj752T1BoB8BUa1n/arcgis/rest/services/"
    + quote("הוד_השרון_סקר_עצים_2023")
    + "/FeatureServer/0",
    timeout=300,
)
OUT_FIELDS = "FID,NUM,SPECIES,TRUNK_DIMM,HEIGHT,CANOPY_DIM"


def stems_cm(value) -> list[float]:
    """`10+8` -> [10.0, 8.0]."""
    return [cm for part in str(value or "").split("+") if (cm := positive(part, below=500))]


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        lat, lon = esri_point(feature.get("geometry"))
        stems = stems_cm(attrs.get("TRUNK_DIMM"))
        diameter = combined_diameter(stems)
        rows.append(
            {
                "tree_id": str(attrs.get("NUM") or "").strip(),
                "species": species_from_hebrew_name(attrs.get("SPECIES")),
                "latitude": lat,
                "longitude": lon,
                "diameter_at_breast_height": cm_to_inches(diameter) if diameter else None,
                "stem_count": stem_count(len(stems)),
                "height_m": positive(attrs.get("HEIGHT"), below=60),
                "crown_width_m": positive(attrs.get("CANOPY_DIM"), below=40),
            }
        )
    return tree_table("ILHOD", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="FID")
    table = stream_to_table(pages, transform, label="Hod HaSharon")
    points = list(zip(table["latitude"].to_pylist(), table["longitude"].to_pylist()))
    ids = number_or_position_ids("hodhasharon", table["tree_id"].to_pylist(), points)
    table = table.set_column(0, "tree_id", pa.array(ids, type=pa.string()))
    table = drop_stacked_coordinates(table, label="Hod HaSharon", identical=("species",))
    table = validate_coordinates(table, city="Hod HaSharon", city_code="ILHOD")
    return enforce_tree_schema(table, city="Hod HaSharon", data_source="HOD_HASHARON_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

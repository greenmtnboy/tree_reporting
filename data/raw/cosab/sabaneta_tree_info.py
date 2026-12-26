#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Sabaneta's urban trees, the municipality's census on ArcGIS Online.

16,590 rows, last changed in August 2024. The layer states no licence, so the trees are displayed with attribution only.

**Keyed on `id`** (`19-105-1`), the census number, where it names one tree; the
rows that repeat or lack one fall back to the position.  Some 1,400 rows are
a point and nothing else -- no number, no name, no height, no trunk -- and
are dropped as never surveyed.

`Nombre_Cie` is the binomial behind a catalogue number (`221. Citrus limon`).
`cap_1_cm` is the trunk circumference in centimetres and `Altura__m_` the
height in metres, 0 unrecorded.  `Cantidad_P` counts pests, not stems.
"""

import re
import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    circumference_cm_to_dbh_inches,
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.tree_rows import number_or_position_ids, positive, tree_table  # noqa: E402

LAYER = FeatureLayer(
    "https://services7.arcgis.com/OsNfmcCXlLRPMVA8/arcgis/rest/services/Arbolado_Urbano/FeatureServer/0",
    timeout=300,
)
OUT_FIELDS = "FID,id,Nombre_Cie,Altura__m_,cap_1_cm"

_CATALOGUE_NUMBER = re.compile(r"^\s*\d+\s*\.\s*")


def surveyed(feature: dict) -> bool:
    attrs = feature["attributes"]
    return any((attrs.get(field) or "").strip() for field in ("id", "Nombre_Cie")) or any(
        positive(attrs.get(field)) for field in ("Altura__m_", "cap_1_cm")
    )


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        lat, lon = esri_point(feature.get("geometry"))
        circumference = positive(attrs.get("cap_1_cm"), below=1600)
        rows.append(
            {
                "tree_id": (attrs.get("id") or "").strip(),
                "species": _CATALOGUE_NUMBER.sub("", attrs.get("Nombre_Cie") or "").strip() or None,
                "latitude": lat,
                "longitude": lon,
                "diameter_at_breast_height": (
                    circumference_cm_to_dbh_inches(circumference) if circumference else None
                ),
                "height_m": positive(attrs.get("Altura__m_"), below=60),
            }
        )
    return tree_table("COSAB", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="FID")
    table = stream_to_table(pages, transform, keep=surveyed, label="Sabaneta")
    points = list(zip(table["latitude"].to_pylist(), table["longitude"].to_pylist()))
    ids = number_or_position_ids("sabaneta", table["tree_id"].to_pylist(), points)
    table = table.set_column(0, "tree_id", pa.array(ids, type=pa.string()))
    table = drop_stacked_coordinates(table, label="Sabaneta", identical=("species",))
    table = validate_coordinates(table, city="Sabaneta", city_code="COSAB")
    return enforce_tree_schema(table, city="Sabaneta", data_source="SABANETA_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

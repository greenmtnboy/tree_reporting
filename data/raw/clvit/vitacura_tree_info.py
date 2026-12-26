#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Vitacura's public trees: the municipality's own register, on ArcGIS Online.

48,681 rows, edited as the crews work (the last edit was days old when this
was written). The layer states no licence, so the trees are displayed with attribution only.

**Keyed on `GlobalID`.**  `Id_Arbol`, the municipal number, repeats twice and
is missing on 16.  Dropped: the 2,138 rows whose general or sanitary state is
`Removido`.

`Especie_No` is the binomial.  `DAP` is the trunk diameter in centimetres,
`Altura_Arb` the height and `diamtero_c` and `diamtero_1` two crown
diameters, in metres, whose mean is published; 0 and -1 are unrecorded, and a
diameter of 500 or more (one reads 121212) is a typing slip.  The planting
date column is empty.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    cm_to_inches,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.tree_rows import positive, tree_table  # noqa: E402

LAYER = FeatureLayer(
    "https://services3.arcgis.com/5vLt4epekc6aLljO/arcgis/rest/services/"
    "Arboles_final_v2/FeatureServer/0",
    timeout=300,
)
OUT_FIELDS = "FID,GlobalID,Especie_No,DAP,Altura_Arb,diamtero_c,diamtero_1,Estado_Gen,Estado_San"


def removed(attrs: dict) -> bool:
    return any("removido" in (attrs.get(field) or "").lower() for field in ("Estado_Gen", "Estado_San"))


def crown_width(attrs: dict) -> float | None:
    widths = [w for f in ("diamtero_c", "diamtero_1") if (w := positive(attrs.get(f), below=40))]
    return sum(widths) / len(widths) if widths else None


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        if removed(attrs):
            continue
        lat, lon = esri_point(feature.get("geometry"))
        centimetres = positive(attrs.get("DAP"), below=500)
        rows.append(
            {
                "tree_id": f"vitacura-{attrs['GlobalID']}",
                "species": attrs.get("Especie_No"),
                "latitude": lat,
                "longitude": lon,
                "diameter_at_breast_height": cm_to_inches(centimetres) if centimetres else None,
                "height_m": positive(attrs.get("Altura_Arb"), below=60),
                "crown_width_m": crown_width(attrs),
            }
        )
    return tree_table("CLVIT", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="FID")
    table = stream_to_table(pages, transform, label="Vitacura")
    table = validate_coordinates(table, city="Vitacura", city_code="CLVIT")
    return enforce_tree_schema(table, city="Vitacura", data_source="VITACURA_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

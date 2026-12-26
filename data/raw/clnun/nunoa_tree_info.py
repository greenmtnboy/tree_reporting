#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Ñuñoa's street trees: the comuna's Catastro de Arbolado Urbano.

59,717 rows on ArcGIS Online, a census brought up to December 2024 in
quarterly columns of its own. The layer states no licence, so the trees are displayed with attribution only.

**`ACTUALIZACION_DICIEMBRE_2024_TIPO` says what stands there now**; `Arbol` and
`Palmera` are kept, and the stumps (`Tocon`, 3,262), empty pits and planting
sites dropped.

**Keyed on `ID`**, the census number, where it names one row; the 422 that name
two fall back to the position.  The points are stored in single precision,
about half a metre here, which is fine for a map and too coarse to be every
tree's id: up to 71 trees share a longitude.

`NOMBRE_CIENTIFICO` is the binomial.  `ALTURA` is the height in metres.
**`DAP` is one of six bands**, published as the band's midpoint; the open top
band (over 80 cm) has none and publishes no diameter.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    cm_to_inches,
    drop_stacked_coordinates,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features  # noqa: E402
from shared.tree_rows import number_or_position_ids, positive, tree_table  # noqa: E402

LAYER = FeatureLayer(
    "https://services6.arcgis.com/wXIYE6xA1E2Vw4Je/arcgis/rest/services/"
    "CATASTRO_ARBOLADO_URBANO_ARCGIS_ONLINE/FeatureServer/0",
    timeout=300,
)
OUT_FIELDS = "FID,ID,NOMBRE_CIENTIFICO,ACTUALIZACION_DICIEMBRE_2024_TIPO,DAP,ALTURA"

STANDING = ("Arbol", "Palmera")
# Trunk-diameter band -> its midpoint in centimetres.
DAP_CM = {
    "Menor a 10 cm": 5,
    "De 10 a 20 cm": 15,
    "De 20 a 30 cm": 25,
    "De 30 a 50 cm": 40,
    "De 50 a 80 cm": 65,
}


def standing(feature: dict) -> bool:
    return feature["attributes"].get("ACTUALIZACION_DICIEMBRE_2024_TIPO") in STANDING


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        lat, lon = esri_point(feature.get("geometry"))
        centimetres = DAP_CM.get((attrs.get("DAP") or "").strip())
        rows.append(
            {
                "tree_id": str(attrs.get("ID") or "").strip(),
                "species": attrs.get("NOMBRE_CIENTIFICO"),
                "latitude": lat,
                "longitude": lon,
                "diameter_at_breast_height": cm_to_inches(centimetres) if centimetres else None,
                "height_m": positive(attrs.get("ALTURA"), below=60),
            }
        )
    return tree_table("CLNUN", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="FID")
    table = stream_to_table(pages, transform, keep=standing, label="Ñuñoa")
    points = list(zip(table["latitude"].to_pylist(), table["longitude"].to_pylist()))
    ids = number_or_position_ids("nunoa", table["tree_id"].to_pylist(), points)
    table = table.set_column(0, "tree_id", pa.array(ids, type=pa.string()))
    table = drop_stacked_coordinates(table, label="Ñuñoa", identical=("species",))
    table = validate_coordinates(table, city="Ñuñoa", city_code="CLNUN")
    return enforce_tree_schema(table, city="Ñuñoa", data_source="NUNOA_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

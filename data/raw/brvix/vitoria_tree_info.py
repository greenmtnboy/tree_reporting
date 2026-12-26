#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Vitória's street trees, from the prefeitura's open-data map service.

Layer 4, `Árvore`, of the `Opendata/HubGeoweb` service: 34,371 trees, most of
them loaded in July 2023 and a few edited since. The layer states no licence, so the trees are displayed with attribution only.

**Keyed on `codArvore`**, the city's tree code; one code names two trees, which
fall back to their position.  `status` 0 is `Retirada` (removed); there were
none, and any that appear are dropped.

`especieTexto` is a Portuguese common name (`vitoria_species.py`).  `cap` is
the trunk circumference in centimetres, 0 unrecorded.  **`altura` is one of
eight bands**, two metres each: the midpoint is published, and the open top
band (over 14 m) has none.
"""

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
from vitoria_species import species_from_vitoria_name  # noqa: E402

LAYER = FeatureLayer(
    "https://gis.vitoria.es.gov.br/arcgis/rest/services/Opendata/HubGeoweb/MapServer/4",
    timeout=300,
)
OUT_FIELDS = "OBJECTID,codArvore,especieTexto,cap,altura,status"

REMOVED = 0
# Height band code -> its midpoint in metres; 8 is "Acima de 14,00 m".
HEIGHT_M = {code: 2.0 * code - 1 for code in range(1, 8)}


def standing(feature: dict) -> bool:
    return feature["attributes"].get("status") != REMOVED


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        lat, lon = esri_point(feature.get("geometry"))
        circumference = positive(attrs.get("cap"))
        rows.append(
            {
                "tree_id": str(attrs.get("codArvore") or ""),
                "species": species_from_vitoria_name(attrs.get("especieTexto")),
                "latitude": lat,
                "longitude": lon,
                "diameter_at_breast_height": (
                    circumference_cm_to_dbh_inches(circumference) if circumference else None
                ),
                "height_m": HEIGHT_M.get(attrs.get("altura")),
            }
        )
    return tree_table("BRVIX", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True)
    table = stream_to_table(pages, transform, keep=standing, label="Vitória")
    points = list(zip(table["latitude"].to_pylist(), table["longitude"].to_pylist()))
    ids = number_or_position_ids("vitoria", table["tree_id"].to_pylist(), points)
    table = table.set_column(0, "tree_id", pa.array(ids, type=pa.string()))
    table = drop_stacked_coordinates(table, label="Vitória", identical=("species",))
    table = validate_coordinates(table, city="Vitória", city_code="BRVIX")
    return enforce_tree_schema(table, city="Vitória", data_source="VITORIA_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

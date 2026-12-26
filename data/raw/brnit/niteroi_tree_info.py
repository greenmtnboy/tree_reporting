#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Niterói's trees: Arbóribus, the city's living tree register.

The public view of the register the Secretaria de Conservação e Serviços
Públicos (SECONSER) works in, on the city's ArcGIS server and edited daily:
64,401 rows when this was written. The layer states no licence, so the trees are displayed with attribution only.

**Keyed on `globalid`.**  Dropped: the 3,307 rows classed `Supressão`, trees
the city has taken down, and those with no position (531).

`tx_especie` is the binomial, typed by hand: the shared misspelling table
folds the common slips.  `Morto` there is a tree standing dead.

**`tx_cap` is the trunk circumference in centimetres, as text.**  12,000 rows
say `Multifurcado` instead, a tree of several stems nobody measured: a stem
count of 2 (a lower bound) and no diameter.  `db_altura` is the height and
`tx_copa` the crown width, in metres, with a few mistyped values past any
tree, nulled; 0 is unrecorded throughout.  `dt_plantio` is the planting date
(3,943 rows).
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (  # noqa: E402
    circumference_cm_to_dbh_inches,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)
from shared.platforms.arcgis import FeatureLayer, esri_ms_to_date, esri_point, iter_features  # noqa: E402
from shared.tree_rows import positive, tree_table  # noqa: E402

LAYER = FeatureLayer(
    "https://sig.niteroi.rj.gov.br/server/rest/services/Hosted/"
    "NGP_SECONSER_ARBORIBUS_P_ARBORIBUS_PUBLICO/FeatureServer/0",
    timeout=300,
)
OUT_FIELDS = "objectid,globalid,tx_classificacao,tx_especie,tx_cap,db_altura,tx_copa,dt_plantio"

REMOVED = "Supressão"
# A circumference past this is a typing slip (5 m of trunk).
MAX_CIRCUMFERENCE_CM = 1600


def transform(features: list[dict]) -> pa.Table:
    rows = []
    for feature in features:
        attrs = feature["attributes"]
        lat, lon = esri_point(feature.get("geometry"))
        if lat is None or (attrs.get("tx_classificacao") or "").strip() == REMOVED:
            continue
        girth = str(attrs.get("tx_cap") or "")
        circumference = positive(girth, below=MAX_CIRCUMFERENCE_CM)
        species = (attrs.get("tx_especie") or "").strip()
        rows.append(
            {
                "tree_id": f"niteroi-{attrs['globalid'].strip('{}').lower()}",
                "species": "Dead" if species.lower() == "morto" else species or None,
                "plant_date": esri_ms_to_date(attrs.get("dt_plantio")),
                "latitude": lat,
                "longitude": lon,
                "diameter_at_breast_height": (
                    circumference_cm_to_dbh_inches(circumference) if circumference else None
                ),
                "stem_count": 2 if girth.strip().lower().startswith("multi") else None,
                "height_m": positive(attrs.get("db_altura"), below=60),
                "crown_width_m": positive(attrs.get("tx_copa"), below=40),
            }
        )
    return tree_table("BRNIT", rows)


def tree_info() -> pa.Table:
    pages = iter_features(LAYER, out_fields=OUT_FIELDS, return_geometry=True, order_by="objectid")
    table = stream_to_table(pages, transform, label="Niterói")
    table = validate_coordinates(table, city="Niterói", city_code="BRNIT")
    return enforce_tree_schema(table, city="Niterói", data_source="NITEROI_OPENDATA")


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

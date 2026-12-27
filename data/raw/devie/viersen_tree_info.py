#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Viersen's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:svie_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`), catalogued on Open.NRW / GovData as "Bäume Stadt
Viersen", published by the Kreis Viersen under Datenlizenz Deutschland –
Zero – Version 2.0.  The town's public trees: **25,242 rows** when this was
written.

**Read as GML** (`krzn_trees.town_features_gml`): the layer holds
`MultiGeometry` features, which the server will not write as GeoJSON, so it
is read in EPSG:25832 and converted with `shared/utm.py`.  189 rows are a
multi-point or multi-geometry of two to eight points: those whose points
coincide are the tree at that point, those with different points have no one
position.  7 points carry an easting with an extra leading digit
(3317423.234) and have none either; 114 rows are dropped for want of a point.

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number and `BEZIRKNUMMER` with `BAUMNUMMER` repeats.  Rows stacked on one
point are dropped unless they agree (`drop_stacked_coordinates`).

**Not trees.**  `gemischte Baumgruppe` and `*gemischte Baumgruppe` (338, a
mixed group of trees recorded as one point) are dropped.  The 225 rows with
no name and `Obst` (28, a fruit tree) publish as `Unknown`.

**Species is `BOTANISCHER_NAME`**, free-typed: the cultivar quoted in single
or double quotes, unquoted, or glued to its epithet (`Gleditsia
triacanthosSunburst`); training forms (`Salix Kopf`, a pollard; `Platanus
hispanica geschnitten`; `Tilia (Dach)`, roof-trained) are not cultivars; a
few orchard trees are named in German (`Apfel "Rote Sternrenette"`).  See
`krzn_trees.parse_species`.  **The rest of the schema is Krefeld's**
(`krzn_trees.trunk_layer_table`): `STAMMDURCHMESSER` the trunk diameter in
centimetres, `KRONENDURCHMESSER` the crown diameter in metres, a 0
unrecorded (2,816 trunks, 2,118 crowns), `STAMMHOEHE` the clear-trunk
height, not mapped.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import drop_stacked_coordinates, enforce_tree_schema, validate_coordinates
from shared.krzn_trees import town_features_gml, trunk_layer_table

TYPE_NAME = "gis:svie_baum"
ID_PREFIX = "viersen"


def transform(features: list[dict]) -> pa.Table:
    return trunk_layer_table(features, city_code="DEVIE", id_prefix=ID_PREFIX, label="Viersen OpenData")


def tree_info() -> pa.Table:
    table = transform(town_features_gml(TYPE_NAME))
    table = drop_stacked_coordinates(
        table, label="Viersen OpenData", identical=("species", "diameter_at_breast_height")
    )
    table = validate_coordinates(table, city="Viersen", city_code="DEVIE")
    table = enforce_tree_schema(table, city="Viersen", data_source="VIERSEN_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

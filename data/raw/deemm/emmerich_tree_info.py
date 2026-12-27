#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Emmerich's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:emme_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`).  Emmerich am Rhein's layer has no catalogue record of its own on GovData or Open.NRW; the
service ("WFS Baum: die Bäume von Krefeld, Kreis Kleve, Kreis Viersen und dem
Kreis Wesel") states its terms in its capabilities, `Fees: Datenlizenz
Deutschland – Zero – Version 2.0`, `Es gelten keine Zugriffsbeschränkungen`,
the licence its catalogued layers carry (Kleve's arrangement).
**10,305 rows** when this was written (2026-12-27).

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number and `BAUMNUMMER` is a number within a street (`STRASSE`).

**The schema is the KRZN's full one** (`krzn_trees.full_layer_table`, Xanten's):
the Latin name in `BOTANISCHER_NAME` with the cultivar in double quotes,
`STAMMDURCHMESSER` the trunk diameter in centimetres, `BAUMHOEHE` the height
and `KRONENDURCHMESSER` the crown diameter in metres, `PFLANZJAHR` the planting
year (January 1 of it); a 0 or blank is unrecorded.

`GEFAELLT` = 1 (2,418 rows, 23%) is a felled tree and is dropped; 55 rows have no
geometry, 32 of them standing trees.  8 rows stacked at 4 points are dropped
(`drop_stacked_coordinates`) and 1 repeat is kept once.  The 17 `AA Laubbaum
unbekannt` (an unidentified broadleaf) publish as `Unknown`.  7,846 trees
before the boundary clip; height, crown and trunk on nine in ten.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import drop_stacked_coordinates, enforce_tree_schema, validate_coordinates
from shared.krzn_trees import full_layer_table, town_features

TYPE_NAME = "gis:emme_baum"
ID_PREFIX = "emmerich"
LABEL = "Emmerich OpenData"


def transform(features: list[dict]) -> pa.Table:
    return full_layer_table(features, city_code="DEEMM", id_prefix=ID_PREFIX, label=LABEL)


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(table, label=LABEL, identical=("species", "diameter_at_breast_height"))
    table = validate_coordinates(table, city="Emmerich am Rhein", city_code="DEEMM")
    table = enforce_tree_schema(table, city="Emmerich am Rhein", data_source="EMMERICH_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

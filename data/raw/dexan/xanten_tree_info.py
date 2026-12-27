#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Xanten's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:xant_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`), catalogued on Open.NRW / GovData as "Xanten Baum"
and "Xanten Baumbestand", published by the Stadt Xanten under Datenlizenz
Deutschland – Zero – Version 2.0.  The town's trees on streets and public
ground: **7,668 rows** when this was written.

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number, and `BAUMNUMMER` is a number within a street (`STRASSE`).  One
row has no geometry; rows stacked on one point are dropped unless they agree
(`drop_stacked_coordinates`).  `GEFAELLT` = 1 (5) is a felled tree and is
dropped.

**Species is `BOTANISCHER_NAME`**, the Latin name with the cultivar in
double quotes (`Acer platanoides "Globosum"`), `spec.`/`sp.` for a tree
known to its genus and an older name in parentheses (`Tilia europaea
(=T.vulgaris)`); see `krzn_trees.parse_species`.  `AA Laubbaum unbekannt`
and `AB Nadelbaum unbekannt` (an unidentified broadleaf or conifer, 15)
publish as `Unknown`.  `BAUMART` is the German name and is not mapped.

**The layer has the KRZN's full schema** (`krzn_trees.full_layer_table`, which
Emmerich, Kevelaer, Issum, Schwalmtal and Bedburg-Hau share).  `STAMMDURCHMESSER` is the
trunk diameter in centimetres (`UMFANG`, the girth, is π times it and is not
mapped), `BAUMHOEHE` the height in metres (`height_m`), `KRONENDURCHMESSER`
the crown diameter in metres (`crown_width_m`) and `PFLANZJAHR` the planting
year, published as January 1 of the year; a 0 or blank is unrecorded.
`ALTERSPHASE` (Jugend-, Reife-, Alterungsphase) is not mapped.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import drop_stacked_coordinates, enforce_tree_schema, validate_coordinates
from shared.krzn_trees import full_layer_table, town_features

TYPE_NAME = "gis:xant_baum"
ID_PREFIX = "xanten"


def transform(features: list[dict]) -> pa.Table:
    return full_layer_table(features, city_code="DEXAN", id_prefix=ID_PREFIX, label="Xanten OpenData")


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(
        table, label="Xanten OpenData", identical=("species", "diameter_at_breast_height")
    )
    table = validate_coordinates(table, city="Xanten", city_code="DEXAN")
    table = enforce_tree_schema(table, city="Xanten", data_source="XANTEN_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Schwalmtal's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:swta_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`).  Catalogued on GovData / Open.NRW as "Bäume Schwalmtal" (`baume-schwalmtal89aa5`),
published by the Gemeinde Schwalmtal under Datenlizenz Deutschland – Zero –
Version 2.0.
**6,443 rows** when this was written (2026-12-27).

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number and `BAUMNUMMER` is a number within a street (`STRASSE`).

**The schema is the KRZN's full one** (`krzn_trees.full_layer_table`, Xanten's):
the Latin name in `BOTANISCHER_NAME` with the cultivar in double quotes,
`STAMMDURCHMESSER` the trunk diameter in centimetres, `BAUMHOEHE` the height
and `KRONENDURCHMESSER` the crown diameter in metres, `PFLANZJAHR` the planting
year (January 1 of it); a 0 or blank is unrecorded.

`GEFAELLT` = 1 (1,268, 20%) is a felled tree and is dropped; 4 rows have no
geometry, and 10 rows stacked at 4 points are dropped
(`drop_stacked_coordinates`).  `Anus spaethii` is Alnus x spaethii (see
SPECIES_MISSPELLINGS).  5,160 trees before the boundary clip.  GovData also
lists "Obstbäume Schwalmtal" (fruit trees); its orchard trees (`Malus sp.`,
193; `Pyrus sp.`, 41) are in this layer.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import drop_stacked_coordinates, enforce_tree_schema, validate_coordinates
from shared.krzn_trees import full_layer_table, town_features

TYPE_NAME = "gis:swta_baum"
ID_PREFIX = "schwalmtal"
LABEL = "Schwalmtal OpenData"


def transform(features: list[dict]) -> pa.Table:
    return full_layer_table(features, city_code="DESWT", id_prefix=ID_PREFIX, label=LABEL)


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(table, label=LABEL, identical=("species", "diameter_at_breast_height"))
    table = validate_coordinates(table, city="Schwalmtal", city_code="DESWT")
    table = enforce_tree_schema(table, city="Schwalmtal", data_source="SCHWALMTAL_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

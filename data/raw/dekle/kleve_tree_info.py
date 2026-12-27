#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Kleve's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:skle_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`).  Kleve's layer has no catalogue record of its own
on GovData or Open.NRW; the service ("WFS Baum: die Bäume von Krefeld, Kreis
Kleve, Kreis Viersen und dem Kreis Wesel") states its terms in its
capabilities, `Fees: Datenlizenz Deutschland – Zero – Version 2.0`, `Es
gelten keine Zugriffsbeschränkungen`, the licence its Krefeld, Moers,
Viersen and Xanten layers carry on GovData.  The town's public trees:
**14,456 rows** when this was written.

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number and `BEZIRKNUMMER` with `BAUMNUMMER` repeats.  59 rows are a
`MultiPoint`, 55 of them of different points, which have no one position and
are dropped.  Rows stacked on one point are dropped unless they agree
(`drop_stacked_coordinates`: 28 rows at 10 points, and 22 repeats).

**Not trees.**  `nicht mehr vorhanden` (136) and `nicht vorhanden` (74), a
site whose tree is gone, and `Frei` (10), an empty site, are dropped.  The
94 rows with no name publish as `Unknown`.

**The schema is Krefeld's** (`krzn_trees.trunk_layer_table`): the Latin name
in `BOTANISCHER_NAME` with the cultivar mostly unquoted (`Pyrus calleriana
Chanticleer`), `STAMMDURCHMESSER` the trunk diameter in centimetres,
`KRONENDURCHMESSER` the crown diameter in metres, a 0 unrecorded (4,666
trunks, 7,904 crowns), and `STAMMHOEHE` the clear-trunk height, not mapped.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import drop_stacked_coordinates, enforce_tree_schema, validate_coordinates
from shared.krzn_trees import town_features, trunk_layer_table

TYPE_NAME = "gis:skle_baum"
ID_PREFIX = "kleve"


def transform(features: list[dict]) -> pa.Table:
    return trunk_layer_table(features, city_code="DEKLE", id_prefix=ID_PREFIX, label="Kleve OpenData")


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(
        table, label="Kleve OpenData", identical=("species", "diameter_at_breast_height")
    )
    table = validate_coordinates(table, city="Kleve", city_code="DEKLE")
    table = enforce_tree_schema(table, city="Kleve", data_source="KLEVE_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))

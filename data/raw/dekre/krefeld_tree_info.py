#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Krefeld's tree register (Baumkataster), from the KRZN tree WFS.

Source: `gis:skre_baum` on the Kommunales Rechenzentrum Niederrhein's WFS
(`shared/krzn_trees.py`), catalogued on Open.NRW / GovData as "Bäume
Krefeld", published by the Stadt Krefeld under Datenlizenz Deutschland –
Zero – Version 2.0.  The public trees of the city: streets, parks and other
city ground; **81,019 rows** when this was written.

**Keyed on position** (`coordinate_tree_id`): the feature id is the server's
row number, and `BEZIRKNUMMER` with `BAUMNUMMER` (district, tree number) is
not unique (18,909 pairs over 81,019 rows).  12 points carry two rows; they
are dropped unless the two agree (`drop_stacked_coordinates`).

**Not trees.**  `geschlossener Bestand` (a closed stand, 123), `Verschiedene
Baumarten` (mixed species, 31) and `Forst` (woodland, 5) are stands recorded
as one point and are dropped.  `neuer Baum` (1,499: a newly planted tree not
yet identified) and the 11 rows with no name publish as `Unknown`.

**Species is `BOTANISCHER_NAME`**, with the cultivar mostly unquoted
(`Tilia vulgaris Pallida`) and `Tilia  species` for a tree known to its
genus; see `shared/krzn_trees.parse_species`.  `BAUMART` is the German name
and is not mapped.  Kleve and Viersen share the schema, so the mapping is
`krzn_trees.trunk_layer_table`.

**Trunk.**  `STAMMDURCHMESSER` is the trunk diameter in centimetres and
**`KRONENDURCHMESSER` the crown diameter in metres** (`crown_width_m`); a 0
is unrecorded (6,356 trunks, 6,711 crowns).  `STAMMHOEHE` is the height of
the clear trunk, up to the crown, not the tree's height, and is not mapped.
There is no planting date and no stem count.
"""

import sys
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import drop_stacked_coordinates, enforce_tree_schema, validate_coordinates
from shared.krzn_trees import town_features, trunk_layer_table

TYPE_NAME = "gis:skre_baum"
ID_PREFIX = "krefeld"


def transform(features: list[dict]) -> pa.Table:
    return trunk_layer_table(
        features, city_code="DEKRE", id_prefix=ID_PREFIX, label="Krefeld OpenData"
    )


def tree_info() -> pa.Table:
    table = transform(town_features(TYPE_NAME))
    table = drop_stacked_coordinates(
        table, label="Krefeld OpenData", identical=("species", "diameter_at_breast_height")
    )
    table = validate_coordinates(table, city="Krefeld", city_code="DEKRE")
    table = enforce_tree_schema(table, city="Krefeld", data_source="KREFELD_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
